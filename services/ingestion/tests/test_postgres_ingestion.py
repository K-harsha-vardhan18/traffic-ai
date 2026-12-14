from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest

from database.migrate import apply_migrations
from traffic_ingestion.errors import (
    InvalidRunStatusTransition,
    ObservationConflictError,
    RunConflictError,
    UnknownRunError,
)
from traffic_ingestion.repository import (
    get_run,
    get_run_metadata,
    ingest_jsonl,
    ingest_observations,
    latest_observations,
    list_runs,
    query_observations,
    register_run,
    run_statistics,
    store_run_metadata,
    update_run_status,
)
from traffic_ingestion.validation import RUN_FIELDS


def unique_observation(make_observation, **overrides):
    payload = make_observation(observation_id=str(uuid4()))
    payload.update(overrides)
    return payload


def test_migrations_are_recorded_and_idempotent(db):
    with db.cursor() as cursor:
        cursor.execute("SELECT version FROM schema_migrations")
        versions = [row["version"] for row in cursor.fetchall()]
    assert versions == [
        "0001_ingestion_schema",
        "0002_network_forecast_decision_tables",
        "0003_run_paused_status",
        "0004_run_controller_type",
        "0005_arrival_forecasts",
    ]
    assert apply_migrations(db) == []


def test_register_run_is_idempotent_and_rejects_config_changes(db, run_payload):
    first = register_run(db, run_payload)
    assert first.created is True
    db.commit()

    second = register_run(db, run_payload)
    assert second.created is False
    assert second.run == run_payload

    status_only = register_run(db, run_payload | {"status": "completed"})
    assert status_only.created is False
    assert status_only.run["status"] == "created"

    with pytest.raises(RunConflictError):
        register_run(db, run_payload | {"scenario_id": "different-scenario"})
    db.rollback()

    assert get_run(db, run_payload["run_id"])["scenario_id"] == run_payload["scenario_id"]


def test_run_status_transitions(db, registered_run):
    assert update_run_status(db, registered_run["run_id"], "running")["status"] == "running"
    assert update_run_status(db, registered_run["run_id"], "completed")["status"] == "completed"
    with pytest.raises(InvalidRunStatusTransition):
        update_run_status(db, registered_run["run_id"], "running")
    db.rollback()


def test_pause_resume_transitions(db, registered_run):
    run_id = registered_run["run_id"]
    for status in ("running", "paused", "running", "paused"):
        assert update_run_status(db, run_id, status)["status"] == status
    # A paused run must resume before it can complete.
    with pytest.raises(InvalidRunStatusTransition):
        update_run_status(db, run_id, "completed")
    assert update_run_status(db, run_id, "cancelled")["status"] == "cancelled"
    with pytest.raises(InvalidRunStatusTransition):
        update_run_status(db, run_id, "running")


def test_created_run_cannot_be_paused(db, registered_run):
    with pytest.raises(InvalidRunStatusTransition):
        update_run_status(db, registered_run["run_id"], "paused")


def test_legacy_1_0_0_row_is_served_as_current_and_can_pause(db, run_payload):
    """A row written before decisions 0005 and 0008 (migration 0004 gave it fixed_time)."""
    db.execute(
        "INSERT INTO simulation_runs (run_id, schema_version, scenario_id, controller_type, seed, duration_s, step_length_s, status)"
        " VALUES (%s, '1.0.0', %s, 'fixed_time', %s, %s, %s, 'running')",
        (run_payload["run_id"], run_payload["scenario_id"], run_payload["seed"],
         run_payload["duration_s"], run_payload["step_length_s"]),
    )
    assert get_run(db, run_payload["run_id"]) == run_payload | {"status": "running"}
    # Re-registering the same run with an older or the current payload is not a conflict.
    old = {k: v for k, v in run_payload.items() if k != "controller_type"}
    for version in ("1.0.0", "1.1.0"):
        assert register_run(db, old | {"schema_version": version}).created is False
    assert register_run(db, run_payload).created is False
    update_run_status(db, run_payload["run_id"], "paused")
    stored = db.execute("SELECT schema_version, status FROM simulation_runs WHERE run_id = %s",
                        (run_payload["run_id"],)).fetchone()
    assert (stored["schema_version"], stored["status"]) == ("1.2.0", "paused")


def test_database_rejects_paused_1_0_0_row(db, run_payload):
    with pytest.raises(psycopg.errors.CheckViolation, match="status_matches_version"):
        db.execute(
            "INSERT INTO simulation_runs (run_id, schema_version, scenario_id, controller_type, seed, duration_s, step_length_s, status)"
            " VALUES (%s, '1.0.0', 'x', 'fixed_time', 1, 10, 1, 'paused')",
            (run_payload["run_id"],),
        )


def test_a_different_controller_is_a_conflict(db, run_payload):
    register_run(db, run_payload)
    with pytest.raises(RunConflictError, match="controller_type"):
        register_run(db, run_payload | {"controller_type": "max_pressure"})


def test_migration_0004_fills_existing_runs_with_fixed_time(database_url, tmp_path):
    """Rows written before migration 0004 (1.0.0 and 1.1.0) read back as fixed_time."""
    import shutil
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row
    from database.migrate import DEFAULT_MIGRATIONS_DIR

    early = tmp_path / "migrations"
    early.mkdir()
    for path in sorted(DEFAULT_MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0004":
            shutil.copy(path, early / path.name)
    schema = f"migration_test_{uuid4().hex}"
    admin = psycopg.connect(database_url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        with psycopg.connect(make_conninfo(database_url, options=f"-c search_path={schema}"), row_factory=dict_row) as conn:
            apply_migrations(conn, early)
            old_ids = [str(uuid4()), str(uuid4())]
            for run_id, version, status in zip(old_ids, ("1.0.0", "1.1.0"), ("completed", "paused")):
                conn.execute("INSERT INTO simulation_runs (run_id, schema_version, scenario_id, seed, duration_s, step_length_s, status)"
                             " VALUES (%s, %s, 'medium', 42, 600, 1, %s)", (run_id, version, status))
            conn.commit()
            assert apply_migrations(conn) == ["0004_run_controller_type", "0005_arrival_forecasts"]
            for run_id in old_ids:
                run = get_run(conn, run_id)
                assert (run["controller_type"], run["schema_version"]) == ("fixed_time", "1.2.0")
            with pytest.raises(psycopg.errors.NotNullViolation):
                conn.execute("INSERT INTO simulation_runs (run_id, schema_version, scenario_id, seed, duration_s, step_length_s, status)"
                             " VALUES (%s, '1.2.0', 'medium', 42, 600, 1, 'created')", (str(uuid4()),))
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_migration_0005_never_drops_forecasts(database_url, tmp_path):
    """The table was never written to; should it have rows after all, nothing is changed."""
    import shutil
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row
    from database.migrate import DEFAULT_MIGRATIONS_DIR

    early = tmp_path / "migrations"
    early.mkdir()
    for path in sorted(DEFAULT_MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0005":
            shutil.copy(path, early / path.name)
    schema = f"migration_test_{uuid4().hex}"
    admin = psycopg.connect(database_url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        with psycopg.connect(make_conninfo(database_url, options=f"-c search_path={schema}"), row_factory=dict_row) as conn:
            apply_migrations(conn, early)
            run_id = str(uuid4())
            conn.execute("INSERT INTO simulation_runs (run_id, schema_version, scenario_id, seed, duration_s, step_length_s, status, controller_type)"
                         " VALUES (%s, '1.2.0', 'medium', 42, 600, 1, 'completed', 'fixed_time')", (run_id,))
            conn.execute("INSERT INTO traffic_forecasts (forecast_id, run_id, schema_version, intersection_id, lane_id,"
                         " issued_at_simulation_time_s, horizon_s, predicted_queue_length_vehicles, model_version)"
                         " VALUES (%s, %s, '1.0.0', 'J1', 'W_J1_0', 10, 60, 4.2, 'old')", (str(uuid4()), run_id))
            conn.commit()
            with pytest.raises(psycopg.errors.NotNullViolation):
                apply_migrations(conn)
            conn.rollback()
            row = conn.execute("SELECT predicted_queue_length_vehicles AS queue FROM traffic_forecasts").fetchone()
            assert row["queue"] == 4.2
            conn.execute("DELETE FROM traffic_forecasts")
            conn.commit()
            assert apply_migrations(conn) == ["0005_arrival_forecasts"]
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_unknown_run_status_update_fails(db):
    with pytest.raises(UnknownRunError):
        update_run_status(db, str(uuid4()), "running")


def test_ingest_and_replay_are_idempotent(db, registered_run, make_observation):
    payload = unique_observation(make_observation)

    first = ingest_observations(db, [payload])
    assert first.received == 1
    assert first.inserted == 1
    assert first.duplicates == 0
    db.commit()

    second = ingest_observations(db, [payload])
    assert second.received == 1
    assert second.inserted == 0
    assert second.duplicates == 1

    rows = query_observations(db, registered_run["run_id"])
    assert rows == [payload]


def test_out_of_order_observations_are_accepted(db, registered_run, make_observation):
    times = [10.0, 5.0, 2.0]
    for time_s in times:
        result = ingest_observations(
            db,
            [unique_observation(make_observation, simulation_time_s=time_s)],
        )
        assert result.inserted == 1

    rows = query_observations(db, registered_run["run_id"])
    assert [row["simulation_time_s"] for row in rows] == [2.0, 5.0, 10.0]


def test_conflicting_duplicate_id_is_rejected(
    db, registered_run, make_observation
):
    payload = unique_observation(make_observation)
    ingest_observations(db, [payload])
    db.commit()

    changed = payload | {"mean_speed_mps": payload["mean_speed_mps"] + 1.0}
    with pytest.raises(ObservationConflictError, match="different contents"):
        ingest_observations(db, [changed])
    db.rollback()

    rows = query_observations(db, registered_run["run_id"])
    assert rows == [payload]


def test_duplicate_natural_key_with_different_id_is_rejected(
    db, registered_run, make_observation
):
    first = unique_observation(make_observation, simulation_time_s=3.0)
    ingest_observations(db, [first])
    db.commit()

    second = unique_observation(make_observation, simulation_time_s=3.0)
    with pytest.raises(ObservationConflictError, match="simulation_time_s"):
        ingest_observations(db, [second])
    db.rollback()

    assert len(query_observations(db, registered_run["run_id"])) == 1


def test_batch_conflict_rolls_back_other_rows(
    db, registered_run, make_observation
):
    existing = unique_observation(make_observation, simulation_time_s=1.0)
    ingest_observations(db, [existing])
    db.commit()

    new_row = unique_observation(make_observation, simulation_time_s=2.0)
    conflicting = unique_observation(make_observation, simulation_time_s=1.0)
    with pytest.raises(ObservationConflictError):
        ingest_observations(db, [new_row, conflicting])
    db.rollback()

    rows = query_observations(db, registered_run["run_id"])
    assert [row["simulation_time_s"] for row in rows] == [1.0]


def test_large_batch_is_chunked(db, registered_run, make_observation):
    batch = [
        unique_observation(make_observation, simulation_time_s=float(index))
        for index in range(1005)
    ]
    result = ingest_observations(db, batch)
    assert result.received == 1005
    assert result.inserted == 1005
    assert run_statistics(db, registered_run["run_id"])["observation_count"] == 1005


def test_batch_insert_across_lanes(db, registered_run, make_observation):
    batch = []
    for lane_id in ("J1_in_0", "J1_in_1"):
        for time_s in (3.0, 1.0, 2.0):
            batch.append(
                unique_observation(
                    make_observation,
                    lane_id=lane_id,
                    simulation_time_s=time_s,
                )
            )

    result = ingest_observations(db, batch)
    assert result.received == 6
    assert result.inserted == 6

    lane_rows = query_observations(
        db, registered_run["run_id"], lane_id="J1_in_1"
    )
    assert [row["simulation_time_s"] for row in lane_rows] == [1.0, 2.0, 3.0]


def test_ingest_jsonl_file(db, registered_run, make_observation, tmp_path):
    payload = unique_observation(make_observation)
    path = tmp_path / "observations.jsonl"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    result = ingest_jsonl(db, str(path), registered_run["run_id"])
    assert result.received == 1
    assert result.inserted == 1
    assert query_observations(db, registered_run["run_id"]) == [payload]


def test_unknown_run_is_rejected(db, make_observation):
    payload = unique_observation(
        make_observation,
        run_id=str(uuid4()),
    )
    with pytest.raises(UnknownRunError):
        ingest_observations(db, [payload])
    db.rollback()


def test_historical_queries_and_statistics(db, registered_run, make_observation):
    batch = [
        unique_observation(make_observation, lane_id="J1_in_0", simulation_time_s=1.0),
        unique_observation(make_observation, lane_id="J1_in_0", simulation_time_s=2.0),
        unique_observation(make_observation, lane_id="J1_in_1", simulation_time_s=2.0),
    ]
    ingest_observations(db, batch)

    window = query_observations(
        db,
        registered_run["run_id"],
        start_s=2.0,
        end_s=2.0,
    )
    assert len(window) == 2
    assert {row["lane_id"] for row in window} == {"J1_in_0", "J1_in_1"}

    latest = latest_observations(db, registered_run["run_id"])
    assert len(latest) == 2
    assert all(row["simulation_time_s"] == 2.0 for row in latest)

    stats = run_statistics(db, registered_run["run_id"])
    assert stats["observation_count"] == 3
    assert stats["lane_count"] == 2
    assert stats["intersection_count"] == 1
    assert stats["start_s"] == 1.0
    assert stats["end_s"] == 2.0


def test_list_runs_filters(db, run_payload):
    register_run(db, run_payload)
    register_run(
        db,
        run_payload
        | {
            "run_id": str(uuid4()),
            "scenario_id": "other-scenario",
            "status": "running",
        },
    )
    db.commit()

    all_runs = list_runs(db)
    assert len(all_runs) == 2
    running = list_runs(db, status="running")
    assert len(running) == 1
    assert running[0]["scenario_id"] == "other-scenario"
    assert set(running[0]) == set(RUN_FIELDS)


def test_run_metadata_is_separate_from_contract_payload(
    db, registered_run
):
    payload = {
        "metadata": {"sumo_version": ["1", "28", "0"]},
        "summary": {"status": "completed", "observation_count": 3},
    }
    store_run_metadata(db, registered_run["run_id"], "metadata.json", payload)
    stored = get_run_metadata(db, registered_run["run_id"])
    assert stored["payload"] == payload
    assert stored["source"] == "metadata.json"

    run = get_run(db, registered_run["run_id"])
    assert set(run) == set(RUN_FIELDS)
    assert "metadata" not in run


def test_metadata_requires_registered_run(db):
    with pytest.raises(UnknownRunError):
        store_run_metadata(db, str(uuid4()), "metadata.json", {"x": 1})
    db.rollback()


def test_database_constraints_reject_invalid_rows(db, registered_run):
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            """
            INSERT INTO traffic_observations (
                observation_id, run_id, schema_version, intersection_id, lane_id,
                simulation_time_s, interval_s, vehicle_count,
                queue_length_vehicles, mean_speed_mps
            ) VALUES (%s, %s, '1.0.0', 'J1', 'J1_in_0', 1, 1, 1, 5, 0)
            """,
            (str(uuid4()), registered_run["run_id"]),
        )
    db.rollback()


def _two_lane_series(make_observation, times):
    return [
        unique_observation(
            make_observation, lane_id=lane, simulation_time_s=float(t)
        )
        for t in times
        for lane in ("J1_J2_0", "N1_J1_0")
    ]


def test_recent_observations_returns_full_trailing_window(
    db, registered_run, make_observation
):
    from traffic_ingestion.repository import recent_observations

    ingest_observations(db, _two_lane_series(make_observation, range(1, 11)))
    run_id = registered_run["run_id"]

    rows = recent_observations(db, run_id, 5)
    # Window is (10 - 5, 10]: times 6..10, both lanes.
    assert len(rows) == 10
    assert {row["simulation_time_s"] for row in rows} == {6.0, 7.0, 8.0, 9.0, 10.0}

    one_lane = recent_observations(db, run_id, 5, lane_id="N1_J1_0")
    assert len(one_lane) == 5
    assert {row["lane_id"] for row in one_lane} == {"N1_J1_0"}

    assert len(recent_observations(db, run_id, 1000)) == 20
    assert recent_observations(db, str(uuid4()), 5) == []
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(Exception):
            recent_observations(db, run_id, bad)


def test_recent_observations_is_not_truncated(db, registered_run, make_observation):
    from traffic_ingestion.repository import recent_observations

    # 1,200 times x 2 lanes = 2,400 rows, above the 1,000-row query default.
    ingest_observations(db, _two_lane_series(make_observation, range(1, 1201)))
    rows = recent_observations(db, registered_run["run_id"], 1200)
    assert len(rows) == 2400


def test_query_page_reports_more_rows(db, registered_run, make_observation):
    from traffic_ingestion.repository import query_observations_page

    ingest_observations(db, _two_lane_series(make_observation, range(1, 4)))
    run_id = registered_run["run_id"]
    rows, has_more = query_observations_page(db, run_id, limit=4)
    assert len(rows) == 4 and has_more is True
    rows, has_more = query_observations_page(db, run_id, limit=4, offset=4)
    assert len(rows) == 2 and has_more is False
    rows, has_more = query_observations_page(db, run_id, limit=6)
    assert len(rows) == 6 and has_more is False


def _schema_dsn(db, database_url):
    from psycopg.conninfo import make_conninfo

    with db.cursor() as cursor:
        cursor.execute("SELECT current_schema() AS schema")
        schema = cursor.fetchone()["schema"]
    return make_conninfo(database_url, options=f"-c search_path={schema}")


def test_cli_query_warns_on_truncation_and_all_pages(
    db, database_url, registered_run, make_observation, capsys
):
    from traffic_ingestion.cli import main

    ingest_observations(db, _two_lane_series(make_observation, range(1, 6)))
    db.commit()
    dsn = _schema_dsn(db, database_url)
    run_id = registered_run["run_id"]

    assert main(["query", "--run-id", run_id, "--limit", "3", "--database-url", dsn]) == 0
    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 3
    assert "truncated at 3 rows" in err and "--offset 3" in err

    assert main(["query", "--run-id", run_id, "--limit", "3", "--all", "--database-url", dsn]) == 0
    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 10
    assert err == ""

    assert main(["recent", "--run-id", run_id, "--seconds", "2", "--database-url", dsn]) == 0
    out, _ = capsys.readouterr()
    times = {json.loads(line)["simulation_time_s"] for line in out.splitlines()}
    assert times == {4.0, 5.0}


def test_topology_tables_enforce_keys(db):
    db.execute(
        "INSERT INTO intersections (network_id, intersection_id, signalized, x_m, y_m) "
        "VALUES ('corridor-3', 'J1', true, 0, 0), ('grid-10', 'J1', true, 0, 0)"
    )
    db.execute(
        "INSERT INTO lanes (network_id, lane_id, intersection_id, edge_id, lane_index, "
        "length_m, speed_limit_mps) VALUES ('corridor-3', 'W_J1_0', 'J1', 'W_J1', 0, 292.8, 13.89)"
    )
    db.commit()
    # Unknown intersection for that network.
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db.execute(
            "INSERT INTO lanes (network_id, lane_id, intersection_id, edge_id, lane_index, "
            "length_m, speed_limit_mps) VALUES ('corridor-3', 'X_0', 'J9', 'X', 0, 10, 10)"
        )
    db.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO lanes (network_id, lane_id, intersection_id, edge_id, lane_index, "
            "length_m, speed_limit_mps) VALUES ('corridor-3', 'J1_x', 'J1', 'E', 0, 0, 10)"
        )
    db.rollback()


FORECAST_COLUMNS = (
    "forecast_id", "run_id", "schema_version", "intersection_id", "lane_id",
    "issued_at_simulation_time_s", "horizon_s",
    "expected_vehicles", "low_vehicles", "high_vehicles", "range_percent", "model_version",
)
DECISION_COLUMNS = (
    "decision_id", "run_id", "schema_version", "intersection_id",
    "effective_at_simulation_time_s", "phase_id", "duration_s", "policy_version",
)


def _insert(db, table, columns, payload):
    placeholders = ", ".join(["%s"] * len(columns))
    db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
        [payload[c] for c in columns],
    )


def _select_contract(db, table, columns, key, value):
    with db.cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(columns)} FROM {table} WHERE {key} = %s", (value,)
        )
        row = dict(cursor.fetchone())
    return {k: str(v) if isinstance(v, UUID) else v for k, v in row.items()}


FIXTURES = Path(__file__).resolve().parents[3] / "packages" / "contracts" / "fixtures"


def load_fixture(name: str) -> dict:
    # Not `from conftest import ...`: other test folders have a conftest module too.
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_forecast_and_decision_tables_store_contract_payloads(db, registered_run):
    run_id = registered_run["run_id"]
    tables = (
        ("traffic_forecasts", FORECAST_COLUMNS, "forecast_id", "TrafficForecast.json"),
        ("signal_decisions", DECISION_COLUMNS, "decision_id", "SignalDecision.json"),
    )
    for table, columns, key, fixture in tables:
        payload = load_fixture(fixture) | {"run_id": run_id}
        _insert(db, table, columns, payload)
        db.commit()
        stored = _select_contract(db, table, columns, key, payload[key])
        assert stored == {c: payload[c] for c in columns}

        # Same natural key under a new ID is rejected.
        with pytest.raises(psycopg.errors.UniqueViolation):
            _insert(db, table, columns, payload | {key: str(uuid4())})
        db.rollback()
        # Unknown run is rejected.
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert(db, table, columns, payload | {key: str(uuid4()), "run_id": str(uuid4())})
        db.rollback()

    for change in ({"horizon_s": 0}, {"schema_version": "1.0.0"}, {"low_vehicles": 4.3}, {"high_vehicles": 4.1},
                   {"low_vehicles": -1}, {"high_vehicles": float("nan")}, {"range_percent": 101}):
        with pytest.raises(psycopg.errors.CheckViolation):
            _insert(db, "traffic_forecasts", FORECAST_COLUMNS,
                    load_fixture("TrafficForecast.json") | {"run_id": run_id, "forecast_id": str(uuid4())} | change)
        db.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(db, "signal_decisions", DECISION_COLUMNS,
                load_fixture("SignalDecision.json")
                | {"run_id": run_id, "decision_id": str(uuid4()), "duration_s": -5})
    db.rollback()
