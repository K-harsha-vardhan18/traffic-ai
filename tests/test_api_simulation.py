"""Plan step 9 "Done when": start, pause, resume and stop work over HTTP with real SUMO.

Requires SUMO, the simulation/ingestion/API packages and TEST_DATABASE_URL.
Skipped otherwise; never faked.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api" / "tests")):
    if path not in sys.path:
        sys.path.insert(0, path)


def _sumo_available() -> bool:
    home = os.environ.get("SUMO_HOME")
    found = lambda name: shutil.which(name) or (home and any((Path(home) / "bin").glob(name + "*")))
    return bool(found("sumo") and found("netconvert"))


pytestmark = [
    pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"),
    pytest.mark.skipif(any(importlib.util.find_spec(name) is None
                           for name in ("traffic_simulation", "traffic_ingestion", "traffic_api")),
                       reason="install the simulation, ingestion and API packages"),
    pytest.mark.skipif(not _sumo_available(), reason="SUMO is not installed"),
]


@pytest.fixture
def api(tmp_path):
    import psycopg
    from psycopg.conninfo import make_conninfo
    from fastapi.testclient import TestClient
    from database.migrate import apply_migrations
    from traffic_api.main import create_app
    from traffic_api.settings import Settings

    url = os.environ["TEST_DATABASE_URL"]
    schema = f"api_sumo_test_{uuid4().hex}"
    admin = psycopg.connect(url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    dsn = make_conninfo(url, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(dsn) as conn:
            apply_migrations(conn)
        # 20x real time: a 120 s scenario takes about 6 s of wall-clock time.
        settings = Settings(database_url=dsn, runs_dir=tmp_path / "runs", sim_speed=20)
        with TestClient(create_app(settings)) as client:
            def rows(run_id):
                with psycopg.connect(dsn) as conn:
                    return conn.execute("SELECT count(*) FROM traffic_observations WHERE run_id = %s",
                                        (run_id,)).fetchone()[0]
            client.rows = rows
            client.runs_dir = settings.runs_dir
            yield client
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_commands_work_over_http_with_sumo(api):
    from api_helpers import command, new_run, wait_for

    run = new_run(scenario_id="low", duration_s=120, seed=42)
    run_id = run["run_id"]
    send = lambda action: api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, action))
    status = lambda: api.get(f"/v1/runs/{run_id}").json()["status"]

    assert api.post("/v1/runs", json=run).status_code == 201
    assert send("start").json()["status"] == "running"
    wait_for(lambda: api.rows(run_id) >= 12 * 10)            # 10 simulated seconds stored live

    assert send("pause").json()["status"] == "paused"
    time.sleep(0.6)
    frozen = api.rows(run_id)
    time.sleep(1.0)
    assert api.rows(run_id) == frozen
    assert frozen < 12 * 120

    assert send("resume").json()["status"] == "running"
    wait_for(lambda: status() == "completed", timeout=60)
    assert api.rows(run_id) == 12 * 120                       # 12 lanes x 120 steps, nothing lost

    summary = json.loads((api.runs_dir / run_id / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "completed"
    assert summary["departed_vehicles"] > 0
    assert summary["teleports_started"] == 0
    # Decision 0008: the stored run and the effective config agree on the controller.
    metadata = json.loads((api.runs_dir / run_id / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["config"]["controller"]["type"] == "fixed_time"
    assert api.get(f"/v1/runs/{run_id}").json()["controller_type"] == "fixed_time"
    # Decision 0010: real KPIs for all three intersections, served from kpis.json.
    from traffic_ingestion.contracts import validate_contract
    kpis = api.get(f"/v1/runs/{run_id}/kpis").json()
    validate_contract("TrafficKpis.schema.json", kpis)
    assert kpis == json.loads((api.runs_dir / run_id / "kpis.json").read_text(encoding="utf-8"))
    assert [w["end_s"] for w in kpis["windows"]] == [60, 120]
    assert [i["intersection_id"] for i in kpis["windows"][0]["intersections"]] == ["J1", "J2", "J3"]
    assert sum(i["arrivals"] for w in kpis["windows"] for i in w["intersections"]) > 0


def test_every_controller_can_be_started_over_http(api):
    """Decisions 0020, 0023: whatever the catalog offers on the Runs page works, with valid live messages."""
    from api_helpers import command, new_run, wait_for
    from traffic_ingestion.contracts import validate_contract

    offered = [c["controller_type"] for c in api.get("/v1/scenarios").json()["controllers"]]
    assert offered == ["actuated", "fixed_time", "max_pressure", "predictive", "reactive", "webster"]
    for name in offered:
        run = new_run(scenario_id="medium", duration_s=90, seed=42, controller_type=name)
        run_id = run["run_id"]
        assert api.post("/v1/runs", json=run).status_code == 201, name
        assert api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "start")).status_code == 202, name
        wait_for(lambda: api.get(f"/v1/runs/{run_id}").json()["status"] == "completed", timeout=60)
        stored = api.get(f"/v1/runs/{run_id}").json()
        assert stored["controller_type"] == name
        metadata = json.loads((api.runs_dir / run_id / "metadata.json").read_text(encoding="utf-8"))
        assert metadata["config"]["controller"]["type"] == name
        assert bool(metadata["controller_settings"]) == (name != "fixed_time")
        for line in (api.runs_dir / run_id / "updates.jsonl").read_text(encoding="utf-8").splitlines():
            validate_contract("SimulationUpdate.schema.json", json.loads(line))
        said = api.runs_dir / run_id / "controller.json"
        assert said.exists() == (name == "predictive"), name
        if name == "predictive":
            report = json.loads(said.read_text(encoding="utf-8"))
            assert (report["decisions"], report["fallbacks"], report["forecast"]["model_version"]) == (17, 0, "arrivals-1")


def test_predictive_over_http_with_a_pause_equals_the_command_line(api, tmp_path):
    """Decision 0023: the API runs the same controller as the command line, and a pause changes nothing."""
    from api_helpers import command, new_run, wait_for
    from traffic_simulation.__main__ import main as simulate

    run = new_run(scenario_id="medium", duration_s=150, seed=2001, controller_type="predictive")
    run_id = run["run_id"]
    send = lambda action: api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, action))
    assert api.post("/v1/runs", json=run).status_code == 201
    assert send("start").json()["status"] == "running"
    wait_for(lambda: api.rows(run_id) >= 12 * 70)
    assert send("pause").json()["status"] == "paused"
    time.sleep(1.0)
    assert send("resume").json()["status"] == "running"
    wait_for(lambda: api.get(f"/v1/runs/{run_id}").json()["status"] == "completed", timeout=90)

    assert simulate(["--scenario", "medium", "--seed", "2001", "--duration", "150", "--controller", "predictive",
                     "--output", str(tmp_path / "cli")]) == 0

    def rows(directory, name):
        lines = (directory / name).read_text(encoding="utf-8").splitlines()
        return [{k: v for k, v in json.loads(line).items() if k not in ("run_id", "observation_id")} for line in lines]
    for name in ("signals.jsonl", "observations.jsonl", "detectors.jsonl"):
        assert rows(api.runs_dir / run_id, name) == rows(tmp_path / "cli", name), name
    report = json.loads((api.runs_dir / run_id / "controller.json").read_text(encoding="utf-8"))
    assert (report["decisions"], report["fallbacks"]) == (29, 0)
    summary = json.loads((api.runs_dir / run_id / "summary.json").read_text(encoding="utf-8"))
    assert summary["controller_commands_applied"] > 10


def test_stop_over_http_ends_sumo(api):
    from api_helpers import command, new_run, wait_for

    run = new_run(scenario_id="low", duration_s=600, seed=1)
    run_id = run["run_id"]
    api.post("/v1/runs", json=run)
    api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "start"))
    wait_for(lambda: api.rows(run_id) > 0)
    managed = api.app.state.runs._runs[run_id]
    sumo = managed.backend.process                             # cleared by the backend once reaped
    assert sumo.poll() is None                                 # SUMO is running
    stopped = api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "stop"))
    assert (stopped.status_code, stopped.json()["status"]) == (202, "cancelled")
    managed.join(30)
    assert sumo.poll() is not None                             # the SUMO process has exited
    assert managed.backend.process is None
    summary = json.loads((api.runs_dir / run_id / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "cancelled"
    wait_for(lambda: api.rows(run_id) == summary["observation_count"])


def test_live_updates_change_while_sumo_runs(api):
    """Step 12 "Done when": WebSocket messages carry changing queues and signals during a real run."""
    from api_helpers import command, new_run, next_message, validate_update

    run = new_run(scenario_id="medium", duration_s=300, seed=42)
    run_id = run["run_id"]
    api.post("/v1/runs", json=run)
    api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "start"))
    received = []
    with api.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        began = time.monotonic()
        while time.monotonic() - began < 3.0:               # about 60 simulated seconds at 20x
            received.append(next_message(ws))
        api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "stop"))
        while not isinstance(received[-1], tuple):
            received.append(next_message(ws))
    assert received[-1] == ("closed", 1000)
    updates = received[:-1]
    assert updates[-1]["status"] == "cancelled"
    running = [u for u in updates if u["status"] == "running"]
    assert len(running) >= 10
    assert running[-1]["simulation_time_s"] > running[0]["simulation_time_s"]
    queues = {tuple(lane["queue_length_vehicles"] for lane in u["lanes"]) for u in running}
    signals = {tuple(i["signal_state"] for i in u["intersections"]) for u in running}
    assert len(queues) > 1, "queue lengths never changed"
    assert len(signals) > 1, "signal states never changed"
    assert all(len(u["lanes"]) == 12 and len(u["intersections"]) == 3 for u in updates)
    recorded = {json.loads(line)["sequence"]: json.loads(line)
                for line in (api.runs_dir / run_id / "updates.jsonl").read_text(encoding="utf-8").splitlines()}
    assert sorted(recorded) == list(range(len(recorded)))
    for update in updates:
        validate_update(update)
        assert recorded[update["sequence"]] == update       # live and replay are the same messages


def test_live_forecasts_with_sumo(api, tmp_path):
    """Step 20: predicted and real arrivals of a real run, recomputed from its recorded files."""
    from api_helpers import command, new_run, wait_for
    from traffic_forecasting.dataset import read_run, run_features
    from traffic_forecasting.live import forecast_validator, report_validator
    from traffic_forecasting.model import load
    from traffic_simulation.__main__ import main as simulate

    run = new_run(scenario_id="varied", duration_s=300, seed=42)
    run_id = run["run_id"]
    report = lambda: api.get(f"/v1/runs/{run_id}/forecasts").json()
    api.post("/v1/runs", json=run)
    api.post(f"/v1/runs/{run_id}/commands", json=command(run_id, "start"))
    live = wait_for(lambda: (r := report()).get("issued_at_s") and r, timeout=60)
    assert live["simulation_time_s"] < 300
    wait_for(lambda: api.get(f"/v1/runs/{run_id}").json()["status"] == "completed", timeout=60)
    api.app.state.runs._runs[run_id].join(30)

    final, directory = report(), api.runs_dir / run_id
    report_validator()(final)
    assert final["traffic"] == "unseen" and final["issued_at_s"] == list(range(60, 301, 5))
    rows = lambda name: [json.loads(line) for line in (directory / name).read_text(encoding="utf-8").splitlines()]

    # The live forecasts are exactly those the model makes afterwards from the recorded files.
    sent = rows("forecasts.jsonl")
    check = forecast_validator()
    for message in sent:
        check(message)
    recorded = read_run(directory, check_seeds=lambda seeds: None)
    times, features = run_features(recorded)
    model, lanes = load(), sorted(recorded.lane_facts)
    later = {(time, lane, horizon): (p.expected[i, k], p.low[i, k], p.high[i, k])
             for time, p in zip(times, map(model.predict, features)) for i, lane in enumerate(lanes)
             for k, horizon in enumerate((15, 30, 45, 60))}
    assert {(m["issued_at_simulation_time_s"], m["lane_id"], m["horizon_s"]):
            (m["expected_vehicles"], m["low_vehicles"], m["high_vehicles"]) for m in sent} == later
    assert len(sent) == 49 * 12 * 4

    # The real arrivals are the counts in detectors.jsonl.
    counted = {(r["lane_id"], r["simulation_time_s"]): r["vehicle_count"] for r in rows("detectors.jsonl") if r["position"] == "advance"}
    seen = 0
    for entry in final["horizons"]:
        for lane in entry["lanes"]:
            for issued, actual in zip(final["issued_at_s"], lane["actual"], strict=True):
                ends = range(round(issued) + 5, round(issued) + entry["horizon_s"] + 1, 5)
                expected = sum(counted[lane["lane_id"], end] for end in ends) if ends[-1] <= 300 else None
                assert actual == expected
                seen += actual or 0
    assert seen > 1000

    # Forecasting changes nothing: a command-line run, which makes no forecasts, is identical.
    assert simulate(["--scenario", "varied", "--seed", "42", "--duration", "300", "--output", str(tmp_path / "plain"),
                     "--kpi-window", "60"]) == 0
    without_id = lambda row: {k: v for k, v in row.items() if k not in ("run_id", "observation_id")}
    for name in ("observations.jsonl", "detectors.jsonl", "signals.jsonl", "kpis.json", "spillback.json", "summary.json"):
        read = lambda path: [without_id(json.loads(text)) for text in
                             ([path.read_text(encoding="utf-8")] if name.endswith(".json") else path.read_text(encoding="utf-8").splitlines())]
        assert read(directory / name) == read(tmp_path / "plain" / name), name
