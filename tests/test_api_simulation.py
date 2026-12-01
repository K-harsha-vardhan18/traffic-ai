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
