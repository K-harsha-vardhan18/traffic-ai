"""Schema and domain validation for ingestion payloads."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
from typing import Any
from uuid import UUID

from .contracts import FORECAST_SCHEMA, OBSERVATION_SCHEMA, RUN_SCHEMA, RUN_SCHEMA_VERSION, validate_contract
from .errors import (
    BatchValidationError,
    ContractValidationError,
    DomainValidationError,
)

OBSERVATION_FIELDS = (
    "schema_version",
    "run_id",
    "observation_id",
    "intersection_id",
    "lane_id",
    "simulation_time_s",
    "interval_s",
    "vehicle_count",
    "queue_length_vehicles",
    "mean_speed_mps",
)

FORECAST_FIELDS = (
    "schema_version",
    "run_id",
    "forecast_id",
    "intersection_id",
    "lane_id",
    "issued_at_simulation_time_s",
    "horizon_s",
    "expected_vehicles",
    "low_vehicles",
    "high_vehicles",
    "range_percent",
    "model_version",
)
FORECAST_NUMBERS = (
    "issued_at_simulation_time_s",
    "horizon_s",
    "expected_vehicles",
    "low_vehicles",
    "high_vehicles",
    "range_percent",
)

RUN_FIELDS = (
    "schema_version",
    "run_id",
    "scenario_id",
    "controller_type",
    "seed",
    "duration_s",
    "step_length_s",
    "status",
)

RUN_STATUSES = frozenset(
    {"created", "running", "paused", "completed", "failed", "cancelled"}
)
# Older SimulationRun versions and the statuses they had; such payloads are upcast.
# 1.0.0 had no "paused" (decision 0005); neither had controller_type (decision 0008).
LEGACY_RUN_STATUSES = {"1.0.0": RUN_STATUSES - {"paused"}, "1.1.0": RUN_STATUSES}
# Before 1.2.0 fixed_time was the only registered controller, so it is exact for older runs.
LEGACY_CONTROLLER_TYPE = "fixed_time"
MAX_POSTGRES_BIGINT = 2**63 - 1
MAX_POSTGRES_INTEGER = 2**31 - 1


@dataclass(frozen=True)
class ValidatedBatch:
    """A validated, single-run observation batch."""

    run_id: str
    rows: tuple[dict[str, Any], ...]
    received: int
    duplicates_within_batch: int


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DomainValidationError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise DomainValidationError(f"{field} must be finite")
    return number


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainValidationError(f"{field} must be an integer")
    return value


def _canonical_uuid(value: str, field: str) -> str:
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise DomainValidationError(f"{field} must be a UUID: {value!r}") from exc


def _differences(left: Mapping[str, Any], right: Mapping[str, Any]) -> str:
    fields = [
        field
        for field in OBSERVATION_FIELDS
        if left.get(field) != right.get(field)
    ]
    if not fields:
        return "contents are equal"
    return ", ".join(f"{field} differs" for field in fields)


def validate_observation(
    payload: Mapping[str, Any],
    explicit_schema_dir: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize one TrafficObservation v1.0.0 payload."""
    if not isinstance(payload, Mapping):
        raise ContractValidationError("TrafficObservation payload must be an object")
    data = dict(payload)
    validate_contract(OBSERVATION_SCHEMA, data, explicit_schema_dir)

    data["run_id"] = _canonical_uuid(data["run_id"], "run_id")
    data["observation_id"] = _canonical_uuid(
        data["observation_id"], "observation_id"
    )
    data["simulation_time_s"] = _finite_number(
        data["simulation_time_s"], "simulation_time_s"
    )
    data["interval_s"] = _finite_number(data["interval_s"], "interval_s")
    data["vehicle_count"] = _integer(data["vehicle_count"], "vehicle_count")
    data["queue_length_vehicles"] = _integer(
        data["queue_length_vehicles"], "queue_length_vehicles"
    )
    for field in ("vehicle_count", "queue_length_vehicles"):
        if data[field] > MAX_POSTGRES_INTEGER:
            raise DomainValidationError(
                f"{field} exceeds PostgreSQL integer range: {data[field]}"
            )
    data["mean_speed_mps"] = _finite_number(
        data["mean_speed_mps"], "mean_speed_mps"
    )

    if data["queue_length_vehicles"] > data["vehicle_count"]:
        raise DomainValidationError(
            "queue_length_vehicles cannot exceed vehicle_count "
            f"({data['queue_length_vehicles']} > {data['vehicle_count']})"
        )
    if data["vehicle_count"] == 0 and data["mean_speed_mps"] != 0:
        raise DomainValidationError(
            "mean_speed_mps must be zero when vehicle_count is zero"
        )

    return {field: data[field] for field in OBSERVATION_FIELDS}


def validate_forecast(
    payload: Mapping[str, Any],
    explicit_schema_dir: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize one TrafficForecast 2.0.0 payload (decision 0017)."""
    if not isinstance(payload, Mapping):
        raise ContractValidationError("TrafficForecast payload must be an object")
    data = dict(payload)
    validate_contract(FORECAST_SCHEMA, data, explicit_schema_dir)
    for field in ("run_id", "forecast_id"):
        data[field] = _canonical_uuid(data[field], field)
    for field in FORECAST_NUMBERS:
        data[field] = _finite_number(data[field], field)
    if not data["low_vehicles"] <= data["expected_vehicles"] <= data["high_vehicles"]:
        raise DomainValidationError(
            "low_vehicles <= expected_vehicles <= high_vehicles must hold "
            f"({data['low_vehicles']}, {data['expected_vehicles']}, {data['high_vehicles']})"
        )
    return {field: data[field] for field in FORECAST_FIELDS}


def validate_run(
    payload: Mapping[str, Any],
    explicit_schema_dir: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize one SimulationRun payload to the current version.

    1.0.0 and 1.1.0 payloads are checked against their own rules, then upcast:
    relabelled, with controller_type "fixed_time" (decisions 0005 and 0008). The
    result always carries the current schema_version.
    """
    if not isinstance(payload, Mapping):
        raise ContractValidationError("SimulationRun payload must be an object")
    data = dict(payload)
    version, status = data.get("schema_version"), data.get("status")
    legacy = LEGACY_RUN_STATUSES.get(version) if isinstance(version, str) else None
    if legacy is not None:
        if isinstance(status, str) and status in RUN_STATUSES - legacy:
            raise ContractValidationError(
                f"SimulationRun {data['schema_version']} has no status {data['status']!r}; "
                f"use schema_version {RUN_SCHEMA_VERSION}"
            )
        if "controller_type" in data:
            raise ContractValidationError(
                f"SimulationRun {version} has no controller_type; use schema_version {RUN_SCHEMA_VERSION}"
            )
        data["controller_type"] = LEGACY_CONTROLLER_TYPE
        data["schema_version"] = RUN_SCHEMA_VERSION
    validate_contract(RUN_SCHEMA, data, explicit_schema_dir)

    data["run_id"] = _canonical_uuid(data["run_id"], "run_id")
    data["seed"] = _integer(data["seed"], "seed")
    if data["seed"] > MAX_POSTGRES_BIGINT:
        raise DomainValidationError(
            f"seed exceeds PostgreSQL bigint range: {data['seed']}"
        )
    data["duration_s"] = _finite_number(data["duration_s"], "duration_s")
    data["step_length_s"] = _finite_number(
        data["step_length_s"], "step_length_s"
    )
    if data["step_length_s"] > data["duration_s"]:
        raise DomainValidationError("step_length_s cannot exceed duration_s")
    if data["status"] not in RUN_STATUSES:
        raise DomainValidationError(
            f"status must be one of {sorted(RUN_STATUSES)}"
        )

    return {field: data[field] for field in RUN_FIELDS}


def dedupe_validated_observations(
    rows: Iterable[Mapping[str, Any]],
    expected_run_id: str | None = None,
) -> ValidatedBatch:
    """Deduplicate exact observations and reject ambiguous duplicates.

    observation_id is the idempotency key. The natural key
    (run_id, lane_id, simulation_time_s) must also be unambiguous.
    """
    normalized_run_id: str | None = None
    if expected_run_id is not None:
        normalized_run_id = _canonical_uuid(expected_run_id, "expected_run_id")

    by_id: dict[str, dict[str, Any]] = {}
    by_natural_key: dict[tuple[str, str, float], dict[str, Any]] = {}
    received = 0
    duplicates = 0

    for raw in rows:
        row = dict(raw)
        received += 1

        run_id = row["run_id"]
        if normalized_run_id is not None and run_id != normalized_run_id:
            raise BatchValidationError(
                f"batch mixes run_id values: expected {normalized_run_id}, got {run_id}"
            )
        if normalized_run_id is None:
            normalized_run_id = run_id

        observation_id = row["observation_id"]
        previous = by_id.get(observation_id)
        if previous is not None:
            if previous == row:
                duplicates += 1
                continue
            raise BatchValidationError(
                f"conflicting duplicate observation_id {observation_id}: "
                f"{_differences(previous, row)}"
            )

        natural_key = (run_id, row["lane_id"], row["simulation_time_s"])
        previous_key = by_natural_key.get(natural_key)
        if previous_key is not None and previous_key["observation_id"] != observation_id:
            raise BatchValidationError(
                "two observations share run_id/lane_id/simulation_time_s "
                f"({run_id}, {row['lane_id']}, {row['simulation_time_s']}) "
                "with different observation_id values: "
                f"{previous_key['observation_id']} and {observation_id}"
            )

        by_id[observation_id] = row
        by_natural_key[natural_key] = row

    if not by_id:
        raise BatchValidationError("observation batch is empty")

    return ValidatedBatch(
        run_id=normalized_run_id or "",
        rows=tuple(by_id.values()),
        received=received,
        duplicates_within_batch=duplicates,
    )


def validate_observation_batch(
    payloads: Iterable[Mapping[str, Any]],
    expected_run_id: str | None = None,
    explicit_schema_dir: str | None = None,
) -> ValidatedBatch:
    """Validate all payloads, then deduplicate and enforce one run per batch."""
    return dedupe_validated_observations(
        (
            validate_observation(payload, explicit_schema_dir)
            for payload in payloads
        ),
        expected_run_id,
    )
