"""PostgreSQL persistence for runs and traffic observations."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
import math
import os
from typing import Any

import psycopg
from psycopg import sql
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .errors import (
    BatchValidationError,
    DomainValidationError,
    ForecastConflictError,
    IngestionError,
    InvalidRunStatusTransition,
    ObservationConflictError,
    RunConflictError,
    UnknownRunError,
)
from .contracts import RUN_SCHEMA_VERSION
from .jsonl import read_jsonl
from .validation import (
    FORECAST_FIELDS,
    OBSERVATION_FIELDS,
    RUN_STATUSES,
    ValidatedBatch,
    validate_forecast,
    validate_observation_batch,
    validate_run,
)

INSERT_CHUNK_SIZE = 1000
RUN_IMMUTABLE_FIELDS = (
    "schema_version",
    "scenario_id",
    "controller_type",
    "seed",
    "duration_s",
    "step_length_s",
)
ALLOWED_STATUS_TRANSITIONS = {
    "created": frozenset({"running", "failed", "cancelled"}),
    "running": frozenset({"paused", "completed", "failed", "cancelled"}),
    # A paused run cannot complete without resuming first (decision 0005).
    "paused": frozenset({"running", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}

_OBSERVATION_SELECT = (
    "SELECT observation_id, run_id, schema_version, intersection_id, lane_id, "
    "simulation_time_s, interval_s, vehicle_count, queue_length_vehicles, "
    "mean_speed_mps FROM traffic_observations"
)
_RUN_SELECT = (
    "SELECT run_id, schema_version, scenario_id, controller_type, seed, duration_s, "
    "step_length_s, status FROM simulation_runs"
)
_INSERT_OBSERVATIONS = """
INSERT INTO traffic_observations (
    observation_id, run_id, schema_version, intersection_id, lane_id,
    simulation_time_s, interval_s, vehicle_count, queue_length_vehicles,
    mean_speed_mps
)
SELECT * FROM unnest(
    %s::uuid[], %s::uuid[], %s::text[], %s::text[], %s::text[],
    %s::double precision[], %s::double precision[],
    %s::integer[], %s::integer[], %s::double precision[]
) AS t(
    observation_id, run_id, schema_version, intersection_id, lane_id,
    simulation_time_s, interval_s, vehicle_count, queue_length_vehicles,
    mean_speed_mps
)
ON CONFLICT (observation_id) DO NOTHING
RETURNING observation_id
"""

_FORECAST_SELECT = f"SELECT {', '.join(FORECAST_FIELDS)} FROM traffic_forecasts"
_INSERT_FORECASTS = f"""
INSERT INTO traffic_forecasts ({', '.join(FORECAST_FIELDS)})
SELECT * FROM unnest(
    %s::text[], %s::uuid[], %s::uuid[], %s::text[], %s::text[],
    %s::double precision[], %s::double precision[], %s::double precision[],
    %s::double precision[], %s::double precision[], %s::double precision[],
    %s::text[]
)
ON CONFLICT (forecast_id) DO NOTHING
RETURNING forecast_id
"""


@dataclass(frozen=True)
class RunRegistration:
    run: dict[str, Any]
    created: bool


@dataclass(frozen=True)
class IngestResult:
    run_id: str
    received: int
    inserted: int
    duplicates: int


def connect(
    database_url: str | None = None,
    *,
    autocommit: bool = False,
) -> psycopg.Connection:
    """Open a connection using an explicit URL or DATABASE_URL."""
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise IngestionError(
            "Database URL is required; pass database_url or set DATABASE_URL"
        )
    return psycopg.connect(
        url,
        autocommit=autocommit,
        row_factory=dict_row,
    )


def _uuid_text(value: Any) -> str:
    return str(value)


def _run_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    # Rows stored as older versions are served as the current one; this is lossless
    # because their statuses are a subset and their controller_type was filled exactly
    # by migration 0004 (decisions 0005 and 0008).
    return {
        "schema_version": RUN_SCHEMA_VERSION,
        "run_id": _uuid_text(row["run_id"]),
        "scenario_id": row["scenario_id"],
        "controller_type": row["controller_type"],
        "seed": row["seed"],
        "duration_s": row["duration_s"],
        "step_length_s": row["step_length_s"],
        "status": row["status"],
    }


def _observation_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = {
        "schema_version": row["schema_version"],
        "run_id": _uuid_text(row["run_id"]),
        "observation_id": _uuid_text(row["observation_id"]),
        "intersection_id": row["intersection_id"],
        "lane_id": row["lane_id"],
        "simulation_time_s": row["simulation_time_s"],
        "interval_s": row["interval_s"],
        "vehicle_count": row["vehicle_count"],
        "queue_length_vehicles": row["queue_length_vehicles"],
        "mean_speed_mps": row["mean_speed_mps"],
    }
    return {field: payload[field] for field in OBSERVATION_FIELDS}


def _forecast_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {field: str(row[field]) if field in ("run_id", "forecast_id") else row[field] for field in FORECAST_FIELDS}


def _same_observation(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return all(left.get(field) == right.get(field) for field in OBSERVATION_FIELDS)


def _chunks(
    rows: Sequence[dict[str, Any]],
    size: int,
) -> Iterator[Sequence[dict[str, Any]]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def _array_parameters(rows: Sequence[dict[str, Any]]) -> tuple[list[Any], ...]:
    return (
        [row["observation_id"] for row in rows],
        [row["run_id"] for row in rows],
        [row["schema_version"] for row in rows],
        [row["intersection_id"] for row in rows],
        [row["lane_id"] for row in rows],
        [row["simulation_time_s"] for row in rows],
        [row["interval_s"] for row in rows],
        [row["vehicle_count"] for row in rows],
        [row["queue_length_vehicles"] for row in rows],
        [row["mean_speed_mps"] for row in rows],
    )


def _fetch_observations_by_ids(
    cursor: psycopg.Cursor,
    observation_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    if not observation_ids:
        return {}
    cursor.execute(
        _OBSERVATION_SELECT + " WHERE observation_id = ANY(%s::uuid[])",
        (list(observation_ids),),
    )
    return {
        _uuid_text(row["observation_id"]): _observation_payload(row)
        for row in cursor.fetchall()
    }


def register_run(
    conn: psycopg.Connection,
    payload: Mapping[str, Any],
    explicit_schema_dir: str | None = None,
) -> RunRegistration:
    """Insert a run or confirm that an identical run already exists.

    Immutable configuration must match. A differing status on an existing run
    is not silently applied; use update_run_status for lifecycle changes.
    """
    data = validate_run(payload, explicit_schema_dir)
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO simulation_runs (
                run_id, schema_version, scenario_id, controller_type, seed,
                duration_s, step_length_s, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id) DO NOTHING
            RETURNING run_id
            """,
            (
                data["run_id"],
                data["schema_version"],
                data["scenario_id"],
                data["controller_type"],
                data["seed"],
                data["duration_s"],
                data["step_length_s"],
                data["status"],
            ),
        )
        if cursor.fetchone() is not None:
            return RunRegistration(run=data, created=True)

        cursor.execute(_RUN_SELECT + " WHERE run_id = %s", (data["run_id"],))
        existing_row = cursor.fetchone()

    if existing_row is None:
        raise RunConflictError(
            f"run {data['run_id']} was created concurrently but could not be read"
        )
    existing = _run_payload(existing_row)
    differences = [
        field
        for field in RUN_IMMUTABLE_FIELDS
        if existing[field] != data[field]
    ]
    if differences:
        raise RunConflictError(
            f"run {data['run_id']} already exists with different "
            + ", ".join(differences)
        )
    return RunRegistration(run=existing, created=False)


def get_run(conn: psycopg.Connection, run_id: str) -> dict[str, Any] | None:
    with conn.cursor() as cursor:
        cursor.execute(_RUN_SELECT + " WHERE run_id = %s", (run_id,))
        row = cursor.fetchone()
    return _run_payload(row) if row else None


def list_runs(
    conn: psycopg.Connection,
    *,
    status: str | None = None,
    scenario_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if status is not None and status not in RUN_STATUSES:
        raise DomainValidationError(f"unknown run status: {status}")
    if not 1 <= limit <= 1000:
        raise DomainValidationError("limit must be between 1 and 1000")
    if offset < 0:
        raise DomainValidationError("offset cannot be negative")

    query = sql.SQL(_RUN_SELECT)
    filters: list[sql.Composable] = []
    parameters: list[Any] = []
    if status is not None:
        filters.append(sql.SQL("status = %s"))
        parameters.append(status)
    if scenario_id is not None:
        filters.append(sql.SQL("scenario_id = %s"))
        parameters.append(scenario_id)
    if filters:
        query = query + sql.SQL(" WHERE ") + sql.SQL(" AND ").join(filters)
    query = query + sql.SQL(
        " ORDER BY created_at DESC, run_id LIMIT %s OFFSET %s"
    )
    parameters.extend([limit, offset])

    with conn.cursor() as cursor:
        cursor.execute(query, parameters)
        rows = cursor.fetchall()
    return [_run_payload(row) for row in rows]


def update_run_status(
    conn: psycopg.Connection,
    run_id: str,
    status: str,
) -> dict[str, Any]:
    if status not in RUN_STATUSES:
        raise DomainValidationError(f"unknown run status: {status}")
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT status FROM simulation_runs WHERE run_id = %s FOR UPDATE",
            (run_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise UnknownRunError(f"run {run_id} does not exist")
        current = row["status"]
        if current == status:
            return get_run(conn, run_id)  # type: ignore[return-value]
        if status not in ALLOWED_STATUS_TRANSITIONS[current]:
            raise InvalidRunStatusTransition(
                f"cannot change run {run_id} from {current} to {status}"
            )
        cursor.execute(
            """
            UPDATE simulation_runs
            SET status = %s, schema_version = %s, updated_at = now()
            WHERE run_id = %s
            """,
            # Every write is a current-version write, so a legacy row can be paused.
            (status, RUN_SCHEMA_VERSION, run_id),
        )
    result = get_run(conn, run_id)
    if result is None:
        raise UnknownRunError(f"run {run_id} disappeared during update")
    return result


def store_run_metadata(
    conn: psycopg.Connection,
    run_id: str,
    source: str,
    payload: Any,
) -> None:
    """Store non-contract Module 1 metadata separately from canonical runs."""
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO simulation_run_metadata (run_id, source, payload)
                VALUES (%s, %s, %s)
                ON CONFLICT (run_id) DO UPDATE
                SET source = EXCLUDED.source,
                    payload = EXCLUDED.payload,
                    imported_at = now()
                """,
                (run_id, source, Jsonb(payload)),
            )
    except ForeignKeyViolation as exc:
        raise UnknownRunError(f"run {run_id} does not exist") from exc


def get_run_metadata(
    conn: psycopg.Connection,
    run_id: str,
) -> dict[str, Any] | None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT run_id, source, payload, imported_at
            FROM simulation_run_metadata
            WHERE run_id = %s
            """,
            (run_id,),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    return {
        "run_id": _uuid_text(row["run_id"]),
        "source": row["source"],
        "payload": row["payload"],
        "imported_at": row["imported_at"],
    }


def _ingest_validated_batch(
    conn: psycopg.Connection,
    batch: ValidatedBatch,
) -> IngestResult:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT run_id FROM simulation_runs WHERE run_id = %s FOR UPDATE",
            (batch.run_id,),
        )
        if cursor.fetchone() is None:
            raise UnknownRunError(
                f"run {batch.run_id} is not registered; register SimulationRun first"
            )

        existing = _fetch_observations_by_ids(
            cursor, [row["observation_id"] for row in batch.rows]
        )
        to_insert: list[dict[str, Any]] = []
        for row in batch.rows:
            previous = existing.get(row["observation_id"])
            if previous is None:
                to_insert.append(row)
                continue
            if _same_observation(previous, row):
                continue
            raise ObservationConflictError(
                f"observation_id {row['observation_id']} already exists "
                "with different contents"
            )

        inserted_ids: list[str] = []
        for chunk in _chunks(to_insert, INSERT_CHUNK_SIZE):
            try:
                cursor.execute(_INSERT_OBSERVATIONS, _array_parameters(chunk))
            except UniqueViolation as exc:
                constraint = exc.diag.constraint_name if exc.diag else None
                if constraint == "traffic_observations_run_lane_time_key":
                    raise ObservationConflictError(
                        "run_id/lane_id/simulation_time_s already exists with "
                        "a different observation_id"
                    ) from exc
                raise ObservationConflictError(
                    f"observation batch conflicts with existing data: {exc}"
                ) from exc
            inserted_ids.extend(
                _uuid_text(row["observation_id"]) for row in cursor.fetchall()
            )

        if len(inserted_ids) < len(to_insert):
            # A concurrent transaction may have inserted an identical ID first.
            # Verify every skipped row is an exact duplicate, not a conflict.
            persisted = _fetch_observations_by_ids(
                cursor, [row["observation_id"] for row in to_insert]
            )
            for row in to_insert:
                current = persisted.get(row["observation_id"])
                if current is None:
                    raise ObservationConflictError(
                        f"observation {row['observation_id']} was not persisted"
                    )
                if not _same_observation(current, row):
                    raise ObservationConflictError(
                        f"observation_id {row['observation_id']} was persisted "
                        "concurrently with different contents"
                    )

    inserted = len(inserted_ids)
    return IngestResult(
        run_id=batch.run_id,
        received=batch.received,
        inserted=inserted,
        duplicates=batch.received - inserted,
    )


def ingest_observations(
    conn: psycopg.Connection,
    payloads: Iterable[Mapping[str, Any]],
    expected_run_id: str | None = None,
    explicit_schema_dir: str | None = None,
) -> IngestResult:
    """Validate and insert a single-run batch in the caller's transaction."""
    batch = validate_observation_batch(
        payloads, expected_run_id, explicit_schema_dir
    )
    return _ingest_validated_batch(conn, batch)


def ingest_forecasts(
    conn: psycopg.Connection,
    payloads: Iterable[Mapping[str, Any]],
    expected_run_id: str,
    explicit_schema_dir: str | None = None,
) -> IngestResult:
    """Validate and insert TrafficForecasts of one run in the caller's transaction.

    Storing an identical forecast again changes nothing; one with the same id or the same
    run, lane, issue time, horizon and model but other contents is refused.
    """
    rows = [validate_forecast(payload, explicit_schema_dir) for payload in payloads]
    if any(row["run_id"] != expected_run_id for row in rows):
        raise BatchValidationError(f"forecasts must all belong to run {expected_run_id}")
    inserted = 0
    with conn.cursor() as cursor:
        for chunk in _chunks(rows, INSERT_CHUNK_SIZE):
            try:
                cursor.execute(_INSERT_FORECASTS, tuple([row[field] for row in chunk] for field in FORECAST_FIELDS))
            except ForeignKeyViolation as exc:
                raise UnknownRunError(f"run {expected_run_id} does not exist") from exc
            except UniqueViolation as exc:
                raise ForecastConflictError(
                    "a forecast for the same lane, issue time, horizon and model "
                    "already exists with a different forecast_id"
                ) from exc
            new = len(cursor.fetchall())
            inserted += new
            if new < len(chunk):
                cursor.execute(
                    _FORECAST_SELECT + " WHERE forecast_id = ANY(%s::uuid[])",
                    ([row["forecast_id"] for row in chunk],),
                )
                stored = {str(row["forecast_id"]): _forecast_payload(row) for row in cursor.fetchall()}
                for row in chunk:
                    if stored[row["forecast_id"]] != row:
                        raise ForecastConflictError(
                            f"forecast_id {row['forecast_id']} already exists with different contents"
                        )
    return IngestResult(expected_run_id, len(rows), inserted, len(rows) - inserted)


def query_forecasts(
    conn: psycopg.Connection,
    run_id: str,
    *,
    lane_id: str | None = None,
    horizon_s: float | None = None,
) -> list[dict[str, Any]]:
    """All forecasts of a run as TrafficForecast payloads, by issue time, lane and horizon."""
    with conn.cursor() as cursor:
        cursor.execute(
            _FORECAST_SELECT + " WHERE run_id = %s AND (%s::text IS NULL OR lane_id = %s) "
            "AND (%s::double precision IS NULL OR horizon_s = %s) "
            "ORDER BY issued_at_simulation_time_s, lane_id, horizon_s, model_version",
            (run_id, lane_id, lane_id, horizon_s, horizon_s),
        )
        return [_forecast_payload(row) for row in cursor.fetchall()]


def ingest_jsonl(
    conn: psycopg.Connection,
    path: str,
    expected_run_id: str | None = None,
    explicit_schema_dir: str | None = None,
) -> IngestResult:
    """Read, validate, and insert one JSONL file in the caller's transaction."""
    batch = read_jsonl(path, expected_run_id, explicit_schema_dir)
    return _ingest_validated_batch(conn, batch)


def _positive_limit(limit: int) -> int:
    if not 1 <= limit <= 10000:
        raise DomainValidationError("limit must be between 1 and 10000")
    return limit


def _finite_bound(value: float | None, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DomainValidationError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise DomainValidationError(f"{field} must be finite")
    return number


def query_observations(
    conn: psycopg.Connection,
    run_id: str,
    *,
    lane_id: str | None = None,
    intersection_id: str | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return contract-shaped observations in deterministic time order.

    At most ``limit`` rows are returned. Use :func:`query_observations_page`
    to learn whether more rows exist, or :func:`recent_observations` for a
    complete trailing time window.
    """
    rows, _ = query_observations_page(
        conn,
        run_id,
        lane_id=lane_id,
        intersection_id=intersection_id,
        start_s=start_s,
        end_s=end_s,
        limit=limit,
        offset=offset,
    )
    return rows


def query_observations_page(
    conn: psycopg.Connection,
    run_id: str,
    *,
    lane_id: str | None = None,
    intersection_id: str | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], bool]:
    """Like :func:`query_observations`, also reporting whether rows remain."""
    limit = _positive_limit(limit)
    if offset < 0:
        raise DomainValidationError("offset cannot be negative")
    start = _finite_bound(start_s, "start_s")
    end = _finite_bound(end_s, "end_s")
    if start is not None and end is not None and start > end:
        raise DomainValidationError("start_s cannot exceed end_s")
    rows = _select_observations(
        conn,
        run_id,
        lane_id=lane_id,
        intersection_id=intersection_id,
        start=start,
        start_inclusive=True,
        end=end,
        limit=limit + 1,
        offset=offset,
    )
    return rows[:limit], len(rows) > limit


def _select_observations(
    conn: psycopg.Connection,
    run_id: str,
    *,
    lane_id: str | None,
    intersection_id: str | None,
    start: float | None,
    start_inclusive: bool,
    end: float | None,
    limit: int | None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    query = sql.SQL(_OBSERVATION_SELECT + " WHERE run_id = %s")
    parameters: list[Any] = [run_id]
    if lane_id is not None:
        query += sql.SQL(" AND lane_id = %s")
        parameters.append(lane_id)
    if intersection_id is not None:
        query += sql.SQL(" AND intersection_id = %s")
        parameters.append(intersection_id)
    if start is not None:
        query += sql.SQL(
            " AND simulation_time_s >= %s"
            if start_inclusive
            else " AND simulation_time_s > %s"
        )
        parameters.append(start)
    if end is not None:
        query += sql.SQL(" AND simulation_time_s <= %s")
        parameters.append(end)
    query += sql.SQL(" ORDER BY simulation_time_s, lane_id, observation_id")
    if limit is not None:
        query += sql.SQL(" LIMIT %s")
        parameters.append(limit)
    if offset:
        query += sql.SQL(" OFFSET %s")
        parameters.append(offset)

    with conn.cursor() as cursor:
        cursor.execute(query, parameters)
        rows = cursor.fetchall()
    return [_observation_payload(row) for row in rows]


def recent_observations(
    conn: psycopg.Connection,
    run_id: str,
    window_s: float,
    *,
    lane_id: str | None = None,
    intersection_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return every observation in the trailing ``window_s`` seconds of a run.

    The window is anchored at the run's latest simulation time T (across all
    lanes) and covers ``(T - window_s, T]``: a 300 s window at 1 s steps holds
    exactly 300 samples per lane. Results are not truncated.
    """
    window = _finite_bound(window_s, "window_s")
    if window is None or window <= 0:
        raise DomainValidationError("window_s must be a positive number")
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT max(simulation_time_s) AS latest "
            "FROM traffic_observations WHERE run_id = %s",
            (run_id,),
        )
        row = cursor.fetchone()
    latest = row["latest"] if row else None
    if latest is None:
        return []
    return _select_observations(
        conn,
        run_id,
        lane_id=lane_id,
        intersection_id=intersection_id,
        start=latest - window,
        start_inclusive=False,
        end=latest,
        limit=None,
    )


def latest_observations(
    conn: psycopg.Connection,
    run_id: str,
) -> list[dict[str, Any]]:
    """Return the latest observation for each lane in a run."""
    query = sql.SQL(
        f"""
        SELECT * FROM (
            SELECT DISTINCT ON (lane_id) {", ".join(OBSERVATION_FIELDS)}
            FROM traffic_observations
            WHERE run_id = %s
            ORDER BY lane_id, simulation_time_s DESC, observation_id DESC
        ) latest
        ORDER BY lane_id
        """
    )
    with conn.cursor() as cursor:
        cursor.execute(query, (run_id,))
        rows = cursor.fetchall()
    return [_observation_payload(row) for row in rows]


def run_statistics(conn: psycopg.Connection, run_id: str) -> dict[str, Any]:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                count(*) AS observation_count,
                count(DISTINCT lane_id) AS lane_count,
                count(DISTINCT intersection_id) AS intersection_count,
                min(simulation_time_s) AS start_s,
                max(simulation_time_s) AS end_s,
                max(queue_length_vehicles) AS max_queue_vehicles,
                avg(queue_length_vehicles)::double precision AS mean_queue_vehicles,
                avg(mean_speed_mps)::double precision AS mean_speed_mps
            FROM traffic_observations
            WHERE run_id = %s
            """,
            (run_id,),
        )
        row = cursor.fetchone()
    return dict(row) if row else {}
