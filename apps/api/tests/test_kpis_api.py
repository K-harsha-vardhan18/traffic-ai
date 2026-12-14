"""GET /v1/runs/{run_id}/kpis (decision 0010) with a fake backend (no SUMO). Needs TEST_DATABASE_URL."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, command, new_run, wait_for
from traffic_api.main import create_app
from traffic_api.settings import Settings
from traffic_ingestion.contracts import validate_contract
from traffic_simulation.kpis import check_kpis


@pytest.fixture
def make_client(schema_dsn, tmp_path):
    clients = []

    def factory(sim_speed=0.0, kpi_window_s=60.0):
        settings = Settings(database_url=schema_dsn, runs_dir=tmp_path / "runs", sim_speed=sim_speed,
                            kpi_window_s=kpi_window_s)
        client = TestClient(create_app(settings, FakeBackend))
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def valid(document):
    validate_contract("TrafficKpis.schema.json", document)
    check_kpis(document)
    return document


def start(client, **run_fields):
    run = new_run(**run_fields)
    assert client.post("/v1/runs", json=run).status_code == 201
    assert client.post(f"/v1/runs/{run['run_id']}/commands", json=command(run["run_id"], "start")).status_code == 202
    return run["run_id"]


def test_unknown_and_unstarted_runs(make_client):
    client = make_client()
    assert client.get(f"/v1/runs/{uuid4()}/kpis").status_code == 404
    assert client.get("/v1/runs/not-a-uuid/kpis").status_code == 404
    run = new_run()
    client.post("/v1/runs", json=run)
    response = client.get(f"/v1/runs/{run['run_id']}/kpis")
    assert response.status_code == 409
    assert "not started" in response.json()["detail"]


def test_live_kpis_then_kpis_json(make_client, tmp_path):
    client = make_client(sim_speed=20.0)
    run_id = start(client, duration_s=150)
    # While the run is live the report comes from memory, with a partial last window.
    live = wait_for(lambda: (r := client.get(f"/v1/runs/{run_id}/kpis")).status_code == 200
                    and r.json()["simulation_time_s"] >= 5 and r.json())
    valid(live)
    assert live["run_id"] == run_id and live["window_s"] == 60
    assert live["windows"][-1]["partial"] is True
    assert live["windows"][-1]["end_s"] == live["simulation_time_s"] or len(live["windows"]) > 1

    wait_for(lambda: client.get(f"/v1/runs/{run_id}").json()["status"] == "completed")
    path = tmp_path / "runs" / run_id / "kpis.json"
    wait_for(path.exists)
    final = valid(client.get(f"/v1/runs/{run_id}/kpis").json())
    assert final == json.loads(path.read_text(encoding="utf-8"))
    assert final["simulation_time_s"] == 150
    assert [(w["start_s"], w["end_s"], w["partial"]) for w in final["windows"]] == [
        (0, 60, False), (60, 120, False), (120, 150, True)]
    # The fake lane always holds v1 and v2: they arrive once, in the first step.
    assert [w["lanes"][0]["arrivals"] for w in final["windows"]] == [2, 0, 0]
    assert [w["intersections"][0]["intersection_id"] for w in final["windows"]] == ["J1"] * 3
    # Queue cycles 0, 1, 2 with time (time % 3): halted vehicle-seconds = sum of queues.
    assert final["windows"][0]["lanes"][0]["halted_vehicle_s"] == sum(t % 3 for t in range(1, 61))

    # Without the file (and no longer live) there is nothing to serve.
    path.unlink()
    assert client.get(f"/v1/runs/{run_id}/kpis").status_code == 409


def test_api_runs_write_spillback_json(make_client, tmp_path):
    from traffic_simulation.spillback import check_document
    client = make_client(sim_speed=0.0)
    run_id = start(client, duration_s=30)
    wait_for(lambda: client.get(f"/v1/runs/{run_id}").json()["status"] == "completed")
    path = tmp_path / "runs" / run_id / "spillback.json"
    wait_for(path.exists)
    document = json.loads(path.read_text(encoding="utf-8"))
    check_document(document)
    assert document["run_id"] == run_id and document["simulation_time_s"] == 30
    # The fake 100 m entry lane queues 0-2 vehicles (7.5 m each): never near spillback.
    [lane] = document["lanes"]
    assert (lane["lane_id"], lane["road_id"], lane["upstream_kind"]) == ("W_J1_0", "W_J1", "entry")
    assert lane["peak_queue_extent_m"] == 15 and lane["storage_vehicles"] == pytest.approx(100 / 7.5)
    assert document["events"] == []


def test_api_runs_write_detectors_jsonl(make_client, tmp_path):
    from traffic_simulation.sensors import check_detector_observation
    client = make_client(sim_speed=0.0)
    run_id = start(client, duration_s=32)
    wait_for(lambda: client.get(f"/v1/runs/{run_id}").json()["status"] == "completed")
    wait_for((tmp_path / "runs" / run_id / "summary.json").exists)
    rows = [json.loads(line) for line in
            (tmp_path / "runs" / run_id / "detectors.jsonl").read_text(encoding="utf-8").splitlines()]
    for row in rows:
        validate_contract("DetectorObservation.schema.json", row)
        check_detector_observation(row)
        assert row["run_id"] == run_id
    # Two sensors on the fake lane, every 5 s; the incomplete last interval is not reported.
    assert [(r["position"], r["simulation_time_s"]) for r in rows] == [
        (position, t) for t in range(5, 31, 5) for position in ("stop", "advance")]


def test_api_runs_write_signals_jsonl(make_client, tmp_path):
    from traffic_simulation.sensors import check_signal_observation
    client = make_client(sim_speed=0.0)
    run_id = start(client, duration_s=42)
    wait_for(lambda: client.get(f"/v1/runs/{run_id}").json()["status"] == "completed")
    wait_for((tmp_path / "runs" / run_id / "summary.json").exists)
    rows = [json.loads(line) for line in
            (tmp_path / "runs" / run_id / "signals.jsonl").read_text(encoding="utf-8").splitlines()]
    for row in rows:
        validate_contract("SignalObservation.schema.json", row)
        check_signal_observation(row)
        assert (row["run_id"], row["lane_id"], row["intersection_id"]) == (run_id, "W_J1_0", "J1")
    assert [r["simulation_time_s"] for r in rows] == list(range(5, 41, 5))
    assert {r["signal"] for r in rows} == {"green"}         # the fake lane has every movement
    assert [r["time_in_signal_s"] for r in rows] == list(range(5, 41, 5))


def test_large_reports_are_compressed(make_client):
    client = make_client(kpi_window_s=10.0)
    run_id = start(client, duration_s=600)
    wait_for(lambda: client.get(f"/v1/runs/{run_id}").json()["status"] == "completed")
    response = client.get(f"/v1/runs/{run_id}/kpis", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert len(valid(response.json())["windows"]) == 60
