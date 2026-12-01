from __future__ import annotations

import json
from uuid import uuid4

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
    assert versions == ["0001_ingestion_schema"]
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
