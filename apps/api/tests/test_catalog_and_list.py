"""Scenario catalogue, run list and the run's controller (decision 0008)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, command, new_run, wait_for
from traffic_api.main import create_app
from traffic_api.settings import Settings

SCENARIOS = Path(__file__).resolve().parents[3] / "services" / "simulation" / "src" / "traffic_simulation" / "scenarios"


@pytest.fixture
def client(schema_dsn, tmp_path):
    settings = Settings(database_url=schema_dsn, runs_dir=tmp_path / "runs", sim_speed=20, max_active_runs=1)
    with TestClient(create_app(settings, FakeBackend)) as test_client:
        test_client.runs_dir = settings.runs_dir
        yield test_client


def test_catalog_lists_every_scenario_file_and_controller(tmp_path):
    from traffic_ingestion.contracts import validate_contract
    from traffic_simulation.controllers import all_controllers

    # No database needed: the catalogue comes from the registries.
    with TestClient(create_app(Settings(runs_dir=tmp_path), FakeBackend)) as client:
        catalog = client.get("/v1/scenarios").json()
    validate_contract("ScenarioCatalog.schema.json", catalog)
    assert [s["scenario_id"] for s in catalog["scenarios"]] == sorted(p.stem for p in SCENARIOS.glob("*.yaml"))
    assert [c["controller_type"] for c in catalog["controllers"]] == sorted(all_controllers())
    assert "predictive" in all_controllers()                     # from traffic_optimization (decision 0023)
    medium = next(s for s in catalog["scenarios"] if s["scenario_id"] == "medium")
    assert (medium["network_id"], medium["intersections"], medium["demand_vph_per_entry"]) == ("corridor-3", 3, 600)
    assert all(s["description"] for s in catalog["scenarios"])


def test_run_list_is_newest_first_and_marks_live_runs(client):
    first, second, third = new_run(), new_run(), new_run()
    for run in (first, second, third):
        assert client.post("/v1/runs", json=run).status_code == 201
    client.post(f"/v1/runs/{second['run_id']}/commands", json=command(second["run_id"], "start"))
    listed = client.get("/v1/runs").json()
    assert [r["run_id"] for r in listed["runs"]][:3] == [third["run_id"], second["run_id"], first["run_id"]]
    assert listed["live_run_ids"] == [second["run_id"]]
    assert all(r["controller_type"] == "fixed_time" and r["schema_version"] == "1.2.0" for r in listed["runs"])
    assert [r["run_id"] for r in client.get("/v1/runs", params={"status": "running"}).json()["runs"]] == [second["run_id"]]
    assert len(client.get("/v1/runs", params={"limit": 1}).json()["runs"]) == 1
    client.post(f"/v1/runs/{second['run_id']}/commands", json=command(second["run_id"], "stop"))
    wait_for(lambda: client.get("/v1/runs").json()["live_run_ids"] == [])


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"status": "sleeping"}])
def test_run_list_rejects_bad_queries(client, params):
    assert client.get("/v1/runs", params=params).status_code == 422


def test_controller_reaches_the_runs_effective_config(client):
    run = new_run(controller_type="fixed_time", duration_s=5)
    client.post("/v1/runs", json=run)
    client.post(f"/v1/runs/{run['run_id']}/commands", json=command(run["run_id"], "start"))
    metadata = json.loads((client.runs_dir / run["run_id"] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["config"]["controller"]["type"] == "fixed_time"
    assert client.get(f"/v1/runs/{run['run_id']}").json()["controller_type"] == "fixed_time"


def test_a_test_seed_is_refused_when_the_run_is_created(client):
    """Change 3, decision 0023: predictive may not run test seeds before the final comparison."""
    response = client.post("/v1/runs", json=new_run(controller_type="predictive", seed=9001))
    assert response.status_code == 422
    assert "test seed" in response.text
    assert client.post("/v1/runs", json=new_run(controller_type="fixed_time", seed=9001)).status_code == 201
    assert client.post("/v1/runs", json=new_run(controller_type="predictive", seed=2001)).status_code == 201


def test_a_different_controller_for_an_existing_run_is_a_conflict(client):
    run = new_run()
    client.post("/v1/runs", json=run)
    assert client.post("/v1/runs", json=run | {"controller_type": "max_pressure"}).status_code == 409
    # Unregistered names are rejected before the stored run is compared.
    assert client.post("/v1/runs", json=run | {"controller_type": "unknown"}).status_code == 422
