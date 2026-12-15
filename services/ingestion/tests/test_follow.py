"""Live ingestion: JSONL tailing (no database) and follow_run (PostgreSQL)."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from uuid import uuid4

import pytest

from traffic_ingestion.errors import (
    BatchValidationError,
    ContractValidationError,
    DomainValidationError,
    ForecastConflictError,
    IngestionError,
    JsonlError,
    UnknownRunError,
)
from traffic_ingestion.follow import JsonlTail, follow_run
from traffic_ingestion.repository import (
    get_run,
    get_run_metadata,
    ingest_forecasts,
    query_forecasts,
    query_observations,
    update_run_status,
)

RUN = "00000000-0000-4000-8000-0000000000aa"


# ---------------------------------------------------------------- JsonlTail

def test_tail_returns_only_complete_lines(tmp_path):
    path = tmp_path / "observations.jsonl"
    tail = JsonlTail(path)
    assert tail.read_new() == []                     # file not created yet
    path.write_bytes(b'{"a": 1}\n{"b": ')
    assert tail.read_new() == [{"a": 1}]
    assert tail.has_partial_line
    with path.open("ab") as handle:
        handle.write(b'2}\n\n{"c": 3}\n')
    assert tail.read_new() == [{"b": 2}, {"c": 3}]
    assert not tail.has_partial_line
    assert tail.read_new() == []


def test_tail_rejects_bad_lines(tmp_path):
    path = tmp_path / "observations.jsonl"
    path.write_bytes(b'{"a": 1}\nnot json\n')
    with pytest.raises(JsonlError, match=":2: invalid JSON"):
        JsonlTail(path).read_new()
    path.write_bytes(b"[1, 2]\n")
    with pytest.raises(JsonlError, match="JSON object"):
        JsonlTail(path).read_new()
    path.write_bytes(b"\xff\xfe\n")
    with pytest.raises(JsonlError, match="UTF-8"):
        JsonlTail(path).read_new()


# ---------------------------------------------------------------- follow_run

def write_json(path: Path, value) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(path)


def metadata(duration=10):
    return {"run_id": RUN, "config": {"scenario_id": "test", "seed": 1, "duration": duration,
                                      "step_length": 1, "controller": {"type": "fixed_time"}}}


def rows_for(make_observation, t):
    return [make_observation(run_id=RUN, observation_id=str(uuid4()), lane_id=lane,
                             simulation_time_s=float(t))
            for lane in ("W_J1_0", "N1_J1_0")]


def fake_simulation(run_dir: Path, make_observation, steps=10, delay=0.02, status="completed",
                    seen_before_summary=None):
    """Write a run directory the way traffic_simulation does, step by step."""
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata(steps))
    with (run_dir / "observations.jsonl").open("w", encoding="utf-8") as handle:
        for t in range(1, steps + 1):
            for row in rows_for(make_observation, t):
                handle.write(json.dumps(row) + "\n")
            handle.flush()
            time.sleep(delay)
    if seen_before_summary is not None:
        seen_before_summary.wait(timeout=10)
    write_json(run_dir / "summary.json", {"run_id": RUN, "status": status, "error": None})


def test_rows_are_committed_while_the_run_is_still_writing(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    first_batch_committed = threading.Event()
    writer = threading.Thread(target=fake_simulation, args=(run_dir, make_observation),
                              kwargs={"seen_before_summary": first_batch_committed})
    writer.start()
    batches_before_summary = []

    def on_batch(progress):
        if not (run_dir / "summary.json").exists():
            batches_before_summary.append(progress.inserted)
            first_batch_committed.set()

    progress = follow_run(db, run_dir, poll_interval_s=0.01, start_timeout_s=10, on_batch=on_batch)
    writer.join()

    assert batches_before_summary and batches_before_summary[0] > 0
    assert (progress.status, progress.inserted, progress.duplicates) == ("completed", 20, 0)
    assert progress.latest_simulation_time_s == 10.0
    assert len(query_observations(db, RUN, limit=100)) == 20
    assert get_run(db, RUN)["status"] == "completed"
    stored = get_run_metadata(db, RUN)
    assert stored["payload"]["summary"]["status"] == "completed"


def test_refollowing_a_finished_run_is_idempotent(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    fake_simulation(run_dir, make_observation, delay=0)
    first = follow_run(db, run_dir, poll_interval_s=0.01)
    again = follow_run(db, run_dir, poll_interval_s=0.01)
    assert (first.inserted, again.inserted, again.duplicates) == (20, 0, 20)
    assert again.status == "completed"


def test_small_batches_and_cancelled_status(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    fake_simulation(run_dir, make_observation, delay=0, status="cancelled")
    progress = follow_run(db, run_dir, poll_interval_s=0.01, batch_size=3)
    assert progress.batches == 7          # 20 rows in batches of 3
    assert progress.status == "cancelled"
    assert get_run(db, RUN)["status"] == "cancelled"


def test_stalled_run_is_marked_failed(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata())
    (run_dir / "observations.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows_for(make_observation, 1)), encoding="utf-8")
    now = [0.0]

    def fake_sleep(seconds):
        now[0] += seconds

    with pytest.raises(IngestionError, match="marked failed"):
        follow_run(db, run_dir, poll_interval_s=5, idle_timeout_s=30,
                   sleep=fake_sleep, clock=lambda: now[0])
    assert get_run(db, RUN)["status"] == "failed"
    assert len(query_observations(db, RUN)) == 2       # rows before the stall are kept


def test_paused_run_is_not_marked_failed(db, tmp_path, make_observation):
    """A pause longer than the idle timeout is not a stall (decision 0005)."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata())
    observations = run_dir / "observations.jsonl"
    observations.write_text("".join(json.dumps(r) + "\n" for r in rows_for(make_observation, 1)),
                            encoding="utf-8")
    now = [0.0]

    def fake_sleep(seconds):
        # Plays the API: pause at t=5, resume at t=100 (idle timeout is 30 s).
        now[0] += seconds
        if now[0] == 5:
            update_run_status(db, RUN, "paused")
            db.commit()
        elif now[0] == 100:
            update_run_status(db, RUN, "running")
            db.commit()
            with observations.open("a", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in rows_for(make_observation, 2)))
            write_json(run_dir / "summary.json", {"run_id": RUN, "status": "completed", "error": None})

    progress = follow_run(db, run_dir, poll_interval_s=5, idle_timeout_s=30,
                          sleep=fake_sleep, clock=lambda: now[0])
    assert (progress.status, progress.inserted) == ("completed", 4)
    assert get_run(db, RUN)["status"] == "completed"


def test_follower_registers_current_run_version(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata())
    write_json(run_dir / "summary.json", {"run_id": RUN, "status": "completed", "error": None})
    follow_run(db, run_dir, poll_interval_s=0.01)
    stored = db.execute("SELECT schema_version, controller_type FROM simulation_runs WHERE run_id = %s", (RUN,)).fetchone()
    assert (stored["schema_version"], stored["controller_type"]) == ("1.2.0", "fixed_time")


def test_run_that_never_started(db, tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_json(run_dir / "summary.json", {"run_id": RUN, "status": "failed", "error": "netconvert missing"})
    with pytest.raises(IngestionError, match="netconvert missing"):
        follow_run(db, run_dir, poll_interval_s=0.01)
    assert get_run(db, RUN) is None


def test_start_timeout(db, tmp_path):
    now = [0.0]
    with pytest.raises(IngestionError, match="no metadata.json"):
        follow_run(db, tmp_path, poll_interval_s=1, start_timeout_s=3,
                   sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])


def test_invalid_observation_rolls_back_batch(db, tmp_path, make_observation):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata())
    good, bad = rows_for(make_observation, 1)
    bad["queue_length_vehicles"] = bad["vehicle_count"] + 1
    (run_dir / "observations.jsonl").write_text(json.dumps(good) + "\n" + json.dumps(bad) + "\n",
                                               encoding="utf-8")
    write_json(run_dir / "summary.json", {"run_id": RUN, "status": "completed", "error": None})
    with pytest.raises(IngestionError):
        follow_run(db, run_dir, poll_interval_s=0.01)
    assert query_observations(db, RUN) == []
    assert get_run(db, RUN)["status"] == "running"


# ---------------------------------------------------------------- forecasts (decision 0018)

def forecast(run_id=RUN, issued=60.0, horizon=60.0, **overrides):
    fixture = json.loads((Path(__file__).resolve().parents[3] / "packages/contracts/fixtures/TrafficForecast.json")
                         .read_text(encoding="utf-8"))
    return fixture | {"run_id": run_id, "forecast_id": str(uuid4()), "issued_at_simulation_time_s": issued,
                      "horizon_s": horizon} | overrides


def write_run(run_dir: Path, make_observation, forecasts: str):
    run_dir.mkdir()
    write_json(run_dir / "metadata.json", metadata())
    (run_dir / "observations.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows_for(make_observation, 1)), encoding="utf-8")
    (run_dir / "forecasts.jsonl").write_text(forecasts, encoding="utf-8")
    write_json(run_dir / "summary.json", {"run_id": RUN, "status": "completed", "error": None})


def test_forecasts_are_stored_once(db, tmp_path, make_observation):
    rows = [forecast(issued=float(t), horizon=float(h)) for t in (60, 65, 70) for h in (15, 60)]
    write_run(tmp_path / "run", make_observation, "".join(json.dumps(row) + "\n" for row in rows))
    assert follow_run(db, tmp_path / "run", batch_size=4).forecasts == 6
    assert query_forecasts(db, RUN) == rows
    assert query_forecasts(db, RUN, horizon_s=60) == rows[1::2]
    assert query_forecasts(db, RUN, lane_id="another") == []
    again = follow_run(db, tmp_path / "run")
    assert (again.forecasts, again.status) == (0, "completed")
    assert len(query_forecasts(db, RUN)) == 6


def test_wrong_forecasts_are_refused(db, tmp_path, make_observation):
    row = forecast()
    write_run(tmp_path / "run", make_observation, json.dumps(row) + "\n")
    follow_run(db, tmp_path / "run")
    for bad, error in ((row | {"high_vehicles": 9}, ForecastConflictError),                         # same id, other numbers
                       (row | {"forecast_id": str(uuid4())}, ForecastConflictError),                # same moment, other id
                       (forecast(issued=65.0, low_vehicles=5), DomainValidationError),              # low above expected
                       (forecast(issued=65.0, schema_version="1.0.0"), ContractValidationError),
                       (forecast(issued=65.0, run_id=str(uuid4())), BatchValidationError)):
        with pytest.raises(error):
            ingest_forecasts(db, [forecast(issued=70.0), bad], RUN)
        db.rollback()
    missing = str(uuid4())
    with pytest.raises(UnknownRunError):
        ingest_forecasts(db, [forecast(run_id=missing)], missing)
    db.rollback()
    assert query_forecasts(db, RUN) == [row]


def test_an_incomplete_last_forecast_is_an_error(db, tmp_path, make_observation):
    write_run(tmp_path / "run", make_observation, json.dumps(forecast()) + "\n" + '{"schema')
    with pytest.raises(JsonlError, match="forecasts.jsonl: last line is incomplete"):
        follow_run(db, tmp_path / "run")
