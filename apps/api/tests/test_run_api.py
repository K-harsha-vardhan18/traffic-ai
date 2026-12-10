"""Run control over HTTP with a fake backend (no SUMO). Needs TEST_DATABASE_URL."""
from __future__ import annotations

import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, command, new_run, wait_for
from traffic_api.main import create_app
from traffic_api.settings import Settings


@pytest.fixture
def make_client(schema_dsn, tmp_path):
    clients = []

    def factory(sim_speed=20.0, max_active_runs=1, backend=FakeBackend):
        settings = Settings(database_url=schema_dsn, runs_dir=tmp_path / "runs", sim_speed=sim_speed,
                            max_active_runs=max_active_runs)
        client = TestClient(create_app(settings, backend))
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)        # a no-op if the test already closed it


@pytest.fixture
def client(make_client):
    return make_client()


def status(client, run_id):
    return client.get(f"/v1/runs/{run_id}").json()["status"]


def stored_rows(query, run_id):
    return query("SELECT count(*) FROM traffic_observations WHERE run_id = %s", run_id)[0][0]


def send(client, run_id, action, command_id=None):
    return client.post(f"/v1/runs/{run_id}/commands", json=command(run_id, action, command_id))


# ---------------------------------------------------------------- runs

def test_create_get_and_repeat(client):
    run = new_run()
    created = client.post("/v1/runs", json=run)
    assert created.status_code == 201
    assert created.json() == run
    assert client.post("/v1/runs", json=run).status_code == 200           # identical repeat
    assert client.get(f"/v1/runs/{run['run_id']}").json() == run
    conflict = client.post("/v1/runs", json=run | {"seed": 7})
    assert conflict.status_code == 409


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_older_run_versions_are_upcast(client, version):
    run = {k: v for k, v in new_run().items() if k != "controller_type"} | {"schema_version": version}
    response = client.post("/v1/runs", json=run)
    assert response.status_code == 201
    assert (response.json()["schema_version"], response.json()["controller_type"]) == ("1.2.0", "fixed_time")


@pytest.mark.parametrize("change", [
    {"scenario_id": "no-such-scenario"},
    {"status": "running"},
    {"duration_s": 10.5},                       # not a whole number of steps
    {"unknown": True},
    {"schema_version": "2.0.0"},
    {"controller_type": "no-such-controller"},   # not registered (decision 0008)
])
def test_invalid_runs_are_422(client, change):
    response = client.post("/v1/runs", json=new_run() | change)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]


def test_unknown_or_malformed_run_is_404(client):
    assert client.get(f"/v1/runs/{uuid4()}").status_code == 404
    assert client.get("/v1/runs/not-a-uuid").status_code == 404
    run_id = str(uuid4())
    assert send(client, run_id, "start").status_code == 404


def test_command_validation(client):
    run = new_run()
    client.post("/v1/runs", json=run)
    other = str(uuid4())
    mismatch = client.post(f"/v1/runs/{run['run_id']}/commands", json=command(other, "start"))
    assert mismatch.status_code == 422
    bad = client.post(f"/v1/runs/{run['run_id']}/commands", json=command(run["run_id"], "restart"))
    assert bad.status_code == 422
    old = client.post(f"/v1/runs/{run['run_id']}/commands",
                      json=command(run["run_id"], "start") | {"schema_version": "1.0.0"})
    assert old.status_code == 422


# ---------------------------------------------------------------- lifecycle

def test_start_pause_resume_stop(client, query, tmp_path):
    run = new_run()
    run_id = run["run_id"]
    client.post("/v1/runs", json=run)

    start_id = str(uuid4())
    started = send(client, run_id, "start", start_id)
    assert started.status_code == 202
    assert started.json()["status"] == "running"
    # Repeating a command is idempotent; reusing its id for something else is not.
    assert send(client, run_id, "start", start_id).status_code == 202
    assert send(client, run_id, "stop", start_id).status_code == 409

    wait_for(lambda: stored_rows(query, run_id) > 0)
    paused = send(client, run_id, "pause")
    assert (paused.status_code, paused.json()["status"]) == (202, "paused")
    time.sleep(0.6)                              # the follower catches up with the last rows
    frozen = stored_rows(query, run_id)
    time.sleep(0.6)
    assert stored_rows(query, run_id) == frozen  # nothing is simulated while paused
    assert send(client, run_id, "pause").status_code == 409

    resumed = send(client, run_id, "resume")
    assert (resumed.status_code, resumed.json()["status"]) == (202, "running")
    wait_for(lambda: stored_rows(query, run_id) > frozen)
    assert send(client, run_id, "resume").status_code == 409

    stopped = send(client, run_id, "stop")
    assert (stopped.status_code, stopped.json()["status"]) == (202, "cancelled")
    assert send(client, run_id, "resume").status_code == 409
    assert send(client, run_id, "stop").status_code == 409

    summary_path = tmp_path / "runs" / run_id / "summary.json"
    wait_for(summary_path.exists)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["status"] == "cancelled"
    wait_for(lambda: stored_rows(query, run_id) == summary["observation_count"])
    assert status(client, run_id) == "cancelled"


def test_run_completes_and_every_row_is_stored(make_client, query):
    client = make_client(sim_speed=0)
    run = new_run(duration_s=20)
    client.post("/v1/runs", json=run)
    assert send(client, run["run_id"], "start").status_code == 202
    wait_for(lambda: status(client, run["run_id"]) == "completed")
    # The follower sets "completed" only after storing every row.
    assert stored_rows(query, run["run_id"]) == 20
    assert send(client, run["run_id"], "pause").status_code == 409


def test_pacing_follows_sim_speed(make_client):
    client = make_client(sim_speed=100)          # 20 simulated seconds take about 0.2 s
    run = new_run(duration_s=20)
    client.post("/v1/runs", json=run)
    began = time.monotonic()
    send(client, run["run_id"], "start")
    wait_for(lambda: status(client, run["run_id"]) == "completed")
    assert time.monotonic() - began >= 0.19


def test_active_run_limit(client):
    first, second = new_run(), new_run()
    for run in (first, second):
        client.post("/v1/runs", json=run)
    assert send(client, first["run_id"], "start").status_code == 202
    limited = send(client, second["run_id"], "start")
    assert limited.status_code == 409
    assert "TRAFFIC_MAX_ACTIVE_RUNS" in limited.json()["detail"]
    send(client, first["run_id"], "stop")
    wait_for(lambda: send(client, second["run_id"], "start").status_code == 202, timeout=10)
    send(client, second["run_id"], "stop")


def test_stop_a_created_run(client):
    run = new_run()
    client.post("/v1/runs", json=run)
    assert send(client, run["run_id"], "stop").json()["status"] == "cancelled"
    assert send(client, run["run_id"], "start").status_code == 409


def test_pause_needs_a_started_run(client):
    run = new_run()
    client.post("/v1/runs", json=run)
    assert send(client, run["run_id"], "pause").status_code == 409


class BrokenBackend(FakeBackend):
    def start(self, config):
        raise RuntimeError("netconvert missing")


def test_start_failure_is_recorded(make_client, query):
    client = make_client(backend=BrokenBackend)
    run = new_run()
    client.post("/v1/runs", json=run)
    response = send(client, run["run_id"], "start")
    assert (response.status_code, response.json()["status"]) == (202, "failed")
    payload = query("SELECT payload FROM simulation_run_metadata WHERE run_id = %s", run["run_id"])[0][0]
    assert "netconvert missing" in payload["api_error"]
    # A failed start never occupies the active-run slot.
    other = new_run()
    client.post("/v1/runs", json=other)
    assert send(client, other["run_id"], "start").status_code == 202
    send(client, other["run_id"], "stop")


def test_shutdown_cancels_active_runs(make_client, schema_dsn):
    import psycopg

    client = make_client()
    run = new_run()
    client.post("/v1/runs", json=run)
    send(client, run["run_id"], "start")
    client.__exit__(None, None, None)            # API process stops
    with psycopg.connect(schema_dsn) as conn:
        stored = conn.execute("SELECT status FROM simulation_runs WHERE run_id = %s", (run["run_id"],)).fetchone()
    assert stored[0] == "cancelled"
