"""GET /v1/runs/{run_id}/forecasts (decision 0018) with a fake backend (no SUMO). Needs TEST_DATABASE_URL."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, command, new_run, wait_for
from traffic_api import runs as runs_module
from traffic_api.main import create_app
from traffic_api.settings import Settings
from traffic_forecasting.live import LiveForecaster, forecast_validator, report_validator

HORIZONS = [15, 30, 45, 60]


@pytest.fixture
def make_client(schema_dsn, tmp_path):
    clients = []

    def factory(sim_speed=0.0):
        settings = Settings(database_url=schema_dsn, runs_dir=tmp_path / "runs", sim_speed=sim_speed)
        client = TestClient(create_app(settings, FakeBackend))
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def send(client, run_id, action):
    return client.post(f"/v1/runs/{run_id}/commands", json=command(run_id, action))


def start(client, **run_fields):
    run = new_run(**run_fields)
    assert client.post("/v1/runs", json=run).status_code == 201
    assert send(client, run["run_id"], "start").json()["status"] == "running"
    return run["run_id"]


def finish(client, run_id, status="completed"):
    client.app.state.runs._runs[run_id].join(30)
    assert client.get(f"/v1/runs/{run_id}").json()["status"] == status


def forecasts(client, run_id, **params):
    return client.get(f"/v1/runs/{run_id}/forecasts", params=params)


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_unknown_and_unstarted_runs_and_horizons(make_client):
    client = make_client()
    assert forecasts(client, uuid4()).status_code == 404
    run = new_run()
    client.post("/v1/runs", json=run)
    response = forecasts(client, run["run_id"])
    assert response.status_code == 409 and "not started" in response.json()["detail"]
    for horizon in (20, "soon"):
        assert forecasts(client, run["run_id"], horizon_s=horizon).status_code == 422


def test_live_report_then_the_file(make_client, tmp_path):
    client = make_client(sim_speed=50.0)
    run_id = start(client, scenario_id="varied", duration_s=200)
    live = wait_for(lambda: (r := forecasts(client, run_id)).status_code == 200 and r.json()["issued_at_s"] and r.json())
    report_validator()(live)
    assert (live["run_id"], live["traffic"], live["model_version"]) == (run_id, "unseen", "arrivals-2")
    assert live["simulation_time_s"] < 200
    finish(client, run_id)

    directory = tmp_path / "runs" / run_id
    final = forecasts(client, run_id).json()
    report_validator()(final)
    assert final == json.loads((directory / "forecast_report.json").read_text(encoding="utf-8"))
    assert final["issued_at_s"] == list(range(60, 201, 5))
    assert [entry["horizon_s"] for entry in final["horizons"]] == HORIZONS
    for entry in final["horizons"]:
        assert forecasts(client, run_id, horizon_s=entry["horizon_s"]).json() == final | {"horizons": [entry]}
    # What the report showed while the run was live is still the same.
    count = len(live["issued_at_s"])
    for before, after in zip(live["horizons"], final["horizons"], strict=True):
        assert [lane["expected"] for lane in before["lanes"]] == [lane["expected"][:count] for lane in after["lanes"]]

    # Served from the files alone, as after a restart of the API.
    client.app.state.runs._runs.clear()
    assert forecasts(client, run_id).json() == final
    (directory / "forecast_report.json").unlink()
    response = forecasts(client, run_id)
    assert response.status_code == 409 and "forecast_report.json" in response.json()["detail"]


def test_messages_are_in_the_file_and_in_postgresql(make_client, tmp_path, query):
    client = make_client()
    run_id = start(client, duration_s=100)
    finish(client, run_id)
    rows = lines(tmp_path / "runs" / run_id / "forecasts.jsonl")
    check = forecast_validator()
    for row in rows:
        check(row)
    assert [(r["issued_at_simulation_time_s"], r["horizon_s"]) for r in rows] == [
        (time, horizon) for time in range(60, 101, 5) for horizon in HORIZONS]
    stored = query("SELECT forecast_id::text, run_id::text, schema_version, lane_id, intersection_id, issued_at_simulation_time_s, "
                   "horizon_s, expected_vehicles, low_vehicles, high_vehicles, range_percent, model_version FROM traffic_forecasts "
                   "ORDER BY issued_at_simulation_time_s, horizon_s")
    keys = ("forecast_id", "run_id", "schema_version", "lane_id", "intersection_id", "issued_at_simulation_time_s",
            "horizon_s", "expected_vehicles", "low_vehicles", "high_vehicles", "range_percent", "model_version")
    assert stored == [tuple(row[key] for key in keys) for row in rows]


def test_pause_resume_and_stop_lose_and_repeat_nothing(make_client, tmp_path, query):
    client = make_client(sim_speed=100.0)
    run_id = start(client, duration_s=3600)
    for count in (3, 8):
        wait_for(lambda: len(forecasts(client, run_id).json()["issued_at_s"]) >= count)
        assert send(client, run_id, "pause").status_code == 202
        paused = forecasts(client, run_id).json()
        assert forecasts(client, run_id).json() == paused
        assert send(client, run_id, "resume").status_code == 202
    assert send(client, run_id, "stop").status_code == 202
    finish(client, run_id, "cancelled")
    final = forecasts(client, run_id).json()
    report_validator()(final)
    times = final["issued_at_s"]
    assert times == [60 + 5 * k for k in range(len(times))] and len(times) >= 8
    rows = lines(tmp_path / "runs" / run_id / "forecasts.jsonl")
    assert [(r["issued_at_simulation_time_s"], r["horizon_s"]) for r in rows] == [(t, h) for t in times for h in HORIZONS]
    assert query("SELECT count(*) FROM traffic_forecasts")[0][0] == len(rows)


def test_a_test_seed_gets_a_run_but_no_forecasts(make_client, tmp_path):
    client = make_client()
    run_id = start(client, scenario_id="varied", seed=9001, duration_s=120)
    finish(client, run_id)
    directory = tmp_path / "runs" / run_id
    assert (directory / "forecasts.jsonl").read_text() == "" and not (directory / "forecast_report.json").exists()
    assert json.loads((directory / "summary.json").read_text())["simulated_duration_s"] == 120
    for _ in range(2):              # from memory, then from the files alone
        response = forecasts(client, run_id)
        assert response.status_code == 409 and "9001 is a test seed" in response.json()["detail"]
        client.app.state.runs._runs.clear()


@pytest.mark.parametrize("failing, reason", [("create_forecaster", "could not start: broken"), ("add", "stopped at t=80 s: broken")])
def test_a_run_survives_failing_forecasts(make_client, tmp_path, monkeypatch, query, failing, reason):
    def broken(*_):
        raise RuntimeError("broken")

    if failing == "add":
        real = LiveForecaster.add
        monkeypatch.setattr(LiveForecaster, "add", lambda self, time_s, *rest: broken() if time_s == 80 else real(self, time_s, *rest))
    else:
        monkeypatch.setattr(runs_module, failing, broken)
    client = make_client()
    run_id = start(client, duration_s=120)
    finish(client, run_id)
    response = forecasts(client, run_id)
    assert response.status_code == 409 and reason in response.json()["detail"]
    assert query("SELECT count(*) FROM traffic_observations")[0][0] == 120
    # Forecasts made before the failure are kept.
    assert query("SELECT count(*) FROM traffic_forecasts")[0][0] == (4 * len(HORIZONS) if failing == "add" else 0)
    assert (tmp_path / "runs" / run_id / "kpis.json").exists()


def test_the_model_is_released_when_the_run_ends(make_client):
    client = make_client()
    run_id = start(client, duration_s=70)
    finish(client, run_id)
    assert client.app.state.runs._runs[run_id].forecaster is None
    assert forecasts(client, run_id).status_code == 200
