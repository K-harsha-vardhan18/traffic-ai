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
