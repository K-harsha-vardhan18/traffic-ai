"""Live updates over the WebSocket with a fake backend (decision 0007). Needs TEST_DATABASE_URL."""
from __future__ import annotations

import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, command, new_run, next_message, validate_update, wait_for
from traffic_api.main import create_app
from traffic_api.settings import Settings


@pytest.fixture
def make_client(schema_dsn, tmp_path):
    clients = []

    def factory(sim_speed=20.0, backend=FakeBackend):
        settings = Settings(database_url=schema_dsn, runs_dir=tmp_path / "runs", sim_speed=sim_speed, max_active_runs=1)
        client = TestClient(create_app(settings, backend))
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def start_run(client, duration_s=600):
    run = new_run(duration_s=duration_s)
    assert client.post("/v1/runs", json=run).status_code == 201
    assert client.post(f"/v1/runs/{run['run_id']}/commands", json=command(run["run_id"], "start")).json()["status"] == "running"
    return run["run_id"]


def send(client, run_id, action):
    return client.post(f"/v1/runs/{run_id}/commands", json=command(run_id, action))


def read_until(websocket, predicate, limit=500):
    """Messages up to and including the first that satisfies predicate."""
    seen = []
    for _ in range(limit):
        message = next_message(websocket)
        seen.append(message)
        if predicate(message):
            return seen
    raise AssertionError(f"no matching message in {limit}")


def replay(tmp_path, run_id):
    path = tmp_path / "runs" / run_id / "updates.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_stream_follows_pause_resume_and_stop(make_client, tmp_path):
    client = make_client()
    run_id = start_run(client)
    with client.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        first = [next_message(ws) for _ in range(3)]
        for update in first:
            validate_update(update)
            assert (update["run_id"], update["status"]) == (run_id, "running")
        assert [u["sequence"] for u in first] == sorted({u["sequence"] for u in first})
        assert first[-1]["simulation_time_s"] > first[0]["simulation_time_s"]
        assert first[-1]["intersections"][0]["intersection_id"] == "J1"

        send(client, run_id, "pause")
        paused = read_until(ws, lambda m: m["status"] == "paused")[-1]
        send(client, run_id, "resume")
        resumed = read_until(ws, lambda m: m["status"] == "running")[-1]
        assert resumed["sequence"] > paused["sequence"]
        # Latest wins on the wire: the resume message may already be replaced by the next step's.
        assert resumed["step"] >= paused["step"]

        send(client, run_id, "stop")
        tail = read_until(ws, lambda m: isinstance(m, tuple))
        assert tail[-1] == ("closed", 1000)
        assert tail[-2]["status"] == "cancelled"

    # The replay file holds every message, in order, with no gaps.
    recorded = replay(tmp_path, run_id)
    assert [u["sequence"] for u in recorded] == list(range(len(recorded)))
    statuses = [u["status"] for u in recorded]
    assert "paused" in statuses and statuses[-1] == "cancelled"
    # Status changes re-send the latest snapshot: pause and resume carry the same step.
    pause_at = statuses.index("paused")
    assert recorded[pause_at + 1]["status"] == "running"
    assert recorded[pause_at + 1]["step"] == recorded[pause_at]["step"] == recorded[pause_at - 1]["step"]
    for update in recorded:
        validate_update(update)


def test_completed_run_ends_with_final_update_and_every_message_is_in_the_replay(make_client, tmp_path):
    client = make_client(sim_speed=20)                    # 10 steps take about 0.5 s
    run_id = start_run(client, duration_s=10)
    with client.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        messages = read_until(ws, lambda m: isinstance(m, tuple))
    assert messages[-1] == ("closed", 1000)
    received = messages[:-1]
    assert received[-1]["status"] == "completed" and received[-1]["step"] == 10
    recorded = {u["sequence"]: u for u in replay(tmp_path, run_id)}
    assert sorted(recorded) == list(range(10))            # one update per step
    for update in received:
        assert recorded[update["sequence"]] == update     # same schema, same content


def test_rate_limit_and_latest_wins(make_client):
    client = make_client(sim_speed=200)                   # 200 steps per second
    run_id = start_run(client, duration_s=3000)
    with client.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        began = time.monotonic()
        received = []
        while time.monotonic() - began < 1.0:
            received.append(next_message(ws))
    send(client, run_id, "stop")
    assert len(received) <= 12, len(received)             # at most ~10 per second
    gaps = [b["sequence"] - a["sequence"] for a, b in zip(received, received[1:])]
    assert max(gaps) > 1                                  # intermediate updates were skipped, not queued


class FailingBackend(FakeBackend):
    def step(self):
        if self.time >= 5:
            raise RuntimeError("SUMO crashed")
        return super().step()


def test_failed_run_sends_a_terminal_update(make_client):
    client = make_client(sim_speed=10, backend=FailingBackend)
    run_id = start_run(client)
    with client.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        tail = read_until(ws, lambda m: isinstance(m, tuple))
    assert tail[-1] == ("closed", 1000)
    assert tail[-2]["status"] == "failed"


def test_unknown_and_not_live_runs_are_closed_with_codes(make_client):
    client = make_client()
    with client.websocket_connect(f"/v1/runs/{uuid4()}/live") as ws:
        assert next_message(ws) == ("closed", 4404)
    with client.websocket_connect("/v1/runs/not-a-uuid/live") as ws:
        assert next_message(ws) == ("closed", 4404)
    created = new_run()
    client.post("/v1/runs", json=created)
    with client.websocket_connect(f"/v1/runs/{created['run_id']}/live") as ws:
        assert next_message(ws) == ("closed", 4409)       # not started yet


def test_finished_run_is_not_live(make_client):
    client = make_client(sim_speed=0)
    run_id = start_run(client, duration_s=5)
    wait_for(lambda: client.app.state.runs.live_hub(run_id) is None)
    with client.websocket_connect(f"/v1/runs/{run_id}/live") as ws:
        assert next_message(ws) == ("closed", 4409)
