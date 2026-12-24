"""Rounds of "Beat the AI" over HTTP and WebSocket (decision 0027), with a stand-in for the simulations.
No database is needed: a round never touches it."""
from __future__ import annotations

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import next_message, wait_for
from traffic_api import games
from traffic_api.main import create_app
from traffic_api.settings import Settings
from traffic_ingestion.contracts import validate_contract
from traffic_simulation.game import PressRefused


class FakeGame:
    """Three seconds long; the player loses 2 s per second, the AI 1 s."""
    seconds, latest, forecast_model = 3, None, "arrivals-2"

    def __init__(self, round_number, directory):
        type(self).latest = self
        self.round_number, self.directory, self.time_s, self.presses, self.closed = round_number, directory, 0, 0, 0

    over = property(lambda self: self.time_s >= self.seconds)

    def start(self):
        return self.frames()

    def step(self):
        self.time_s += 1
        return self.frames()

    def frames(self):
        return {side: {"side": side, "time_s": self.time_s, "duration_s": 180, "green_s": 7,
                       "signals": {"north": "green", "east": "red", "south": "green", "west": "red"},
                       "delay_s": {"player": 2 * self.time_s, "ai": self.time_s}, "waiting_to_enter": 0, "cars": []}
                for side in ("player", "ai")}

    def end_green(self):
        if self.presses:
            raise PressRefused("no road has green right now")
        self.presses += 1

    def result(self):
        side = lambda delay: {"total_delay_s": delay, "cars": 5, "cars_finished": 1}
        return {"winner": "ai", "player": side(2 * self.time_s), "ai": side(self.time_s)}

    def close(self):
        self.closed += 1


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    clients = []

    def factory(game=FakeGame, second_s=0.01, alone_s=5.0, seconds=3, max_active_runs=1):
        monkeypatch.setattr(games, "SECOND_S", second_s)
        monkeypatch.setattr(games, "ALONE_S", alone_s)
        monkeypatch.setattr(FakeGame, "seconds", seconds)
        client = TestClient(create_app(Settings(runs_dir=tmp_path, max_active_runs=max_active_runs)))
        client.__enter__()
        client.app.state.games.create = game
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def new_round(**overrides):
    return {"schema_version": "1.0.0", "game_id": str(uuid4()), "round_number": 17, "speed": 1, "duration_s": 180,
            "status": "ready", "forecast_model": None, "result": None, **overrides}


def command(game_id, action, command_id=None):
    return {"schema_version": "1.0.0", "game_id": game_id, "command_id": command_id or str(uuid4()), "action": action}


def create(client, **overrides):
    response = client.post("/v1/games", json=new_round(**overrides))
    assert response.status_code == 201, response.text
    validate_contract("GameRound.schema.json", response.json())
    return response.json()["game_id"]


def send(client, game_id, action, **more):
    return client.post(f"/v1/games/{game_id}/commands", json=command(game_id, action, **more))


def until_closed(websocket):
    messages = []
    while not isinstance(message := next_message(websocket), tuple):
        validate_contract("GameUpdate.schema.json", message)
        messages.append(message)
    return messages, message


def test_a_round_from_start_to_replay(make_client):
    client = make_client(second_s=0.15)
    game_id = create(client)
    url = f"/v1/games/{game_id}"
    assert client.get(url).json() | {"status": "", "forecast_model": ""} == new_round(game_id=game_id, status="", forecast_model="")
    assert client.get(url).json()["forecast_model"] == "arrivals-2"
    assert send(client, game_id, "end_green").status_code == 409            # not running yet
    assert client.get(url + "/replay").status_code == 409                    # would show the AI's signals
    with client.websocket_connect(url + "/live") as ws:
        messages, closed = until_closed(ws)
    assert closed == ("closed", 1000)
    assert [m["status"] for m in messages] == ["ready", "running", "running", "completed"]
    assert [m["time_s"] for m in messages] == [0, 1, 2, 3]
    assert {m["side"] for m in messages} == {"player"}                       # the AI's junction stays hidden
    done = client.get(url).json()
    validate_contract("GameRound.schema.json", done)
    assert (done["status"], done["result"]) == ("completed", FakeGame.latest.result())
    replay = client.get(url + "/replay").json()
    assert replay["player"] == messages
    assert [f["side"] for f in replay["ai"]] == ["ai"] * 4
    for frame in replay["ai"]:
        validate_contract("GameUpdate.schema.json", frame)
    wait_for(lambda: FakeGame.latest.closed)
    assert not FakeGame.latest.directory.exists()                            # nothing stays on disk
    assert send(client, game_id, "abandon").status_code == 409
    with client.websocket_connect(url + "/live") as ws:
        assert next_message(ws) == ("closed", 4409)


def test_presses(make_client):
    client = make_client(seconds=1000)
    game_id = create(client)
    with client.websocket_connect(f"/v1/games/{game_id}/live") as ws:
        while next_message(ws)["status"] != "running":
            pass
        press = command(game_id, "end_green")
        url = f"/v1/games/{game_id}/commands"
        assert client.post(url, json=press).status_code == 202
        assert client.post(url, json=press).status_code == 202                # the same command again: done once
        assert FakeGame.latest.presses == 1
        assert client.post(url, json=press | {"action": "abandon"}).status_code == 409
        refused = command(game_id, "end_green")
        for _ in range(2):                                                    # refused, and refused again
            response = client.post(url, json=refused)
            assert (response.status_code, response.json()["detail"]) == (409, "no road has green right now")
        assert client.post(url, json=command(str(uuid4()), "end_green")).status_code == 422
        assert client.post(url, json=press | {"action": "start"}).status_code == 422
        assert send(client, game_id, "abandon").json()["status"] == "abandoned"
        messages, closed = until_closed(ws)
        assert (messages[-1]["status"], closed) == ("abandoned", ("closed", 1000))
    assert client.get(f"/v1/games/{game_id}").json()["result"] is None
    assert client.get(f"/v1/games/{game_id}/replay").status_code == 409


def test_bad_rounds_are_refused(make_client):
    client = make_client()
    for wrong in ({"round_number": 0}, {"round_number": 1000}, {"round_number": 9001}, {"speed": 3}, {"duration_s": 60}, {"status": "running"},
                  {"forecast_model": "mine"}, {"level": "easy"}, {"schema_version": "2.0.0"}):
        assert client.post("/v1/games", json=new_round(**wrong)).status_code == 422, wrong
    for missing in (str(uuid4()), "not-a-uuid"):
        assert client.get(f"/v1/games/{missing}").status_code == 404
        assert client.post(f"/v1/games/{missing}/commands", json=command(str(uuid4()), "end_green")).status_code == 404
        with client.websocket_connect(f"/v1/games/{missing}/live") as ws:
            assert next_message(ws) == ("closed", 4404)


@pytest.mark.parametrize("limit", [1, 2])
def test_one_round_at_a_time_and_an_old_one_is_forgotten(make_client, limit):
    client = make_client(max_active_runs=limit)
    first = create(client)
    assert client.post("/v1/games", json=new_round()).status_code == 409
    assert send(client, first, "abandon").status_code == 202
    wait_for(lambda: not client.app.state.runs.other_active())
    assert client.post("/v1/games", json=new_round(game_id=first)).status_code == 409
    create(client)
    assert client.get(f"/v1/games/{first}").status_code == 404


def test_a_round_and_a_run_share_the_limit(make_client):
    from traffic_api.runs import CommandRejected

    client = make_client()
    runs = client.app.state.runs
    game_id = create(client)
    with pytest.raises(CommandRejected), runs.slot():       # what starting a run asks for
        pass
    send(client, game_id, "abandon")
    wait_for(lambda: not runs.other_active())
    with runs.slot():
        pass
    runs._runs["r"] = type("Active", (), {"active": True, "runner": None})()
    try:
        assert client.post("/v1/games", json=new_round()).status_code == 409
    finally:
        del runs._runs["r"]


def test_without_a_browser_a_round_is_abandoned(make_client):
    client = make_client(alone_s=0.2, seconds=10_000)
    never = create(client)
    wait_for(lambda: client.get(f"/v1/games/{never}").json()["status"] == "abandoned", timeout=5)
    wait_for(lambda: not client.app.state.runs.other_active())
    left = create(client)
    with client.websocket_connect(f"/v1/games/{left}/live") as ws:
        while next_message(ws)["status"] != "running":
            pass
        time.sleep(0.4)                                     # longer than allowed, but the browser is there
        assert client.get(f"/v1/games/{left}").json()["status"] == "running"
    wait_for(lambda: client.get(f"/v1/games/{left}").json()["status"] == "abandoned", timeout=5)


def test_failures_free_the_slot(make_client):
    class NoStart(FakeGame):
        def start(self):
            raise RuntimeError("SUMO is missing")

    class Breaks(FakeGame):
        def step(self):
            raise RuntimeError("SUMO crashed")

    client = make_client(game=NoStart)
    response = client.post("/v1/games", json=new_round())
    assert (response.status_code, response.json()["detail"]) == (503, "the round could not start: SUMO is missing")
    client.app.state.games.create = Breaks
    game_id = create(client)
    with client.websocket_connect(f"/v1/games/{game_id}/live") as ws:
        messages, closed = until_closed(ws)
    assert (messages[-1]["status"], closed) == ("failed", ("closed", 1000))
    client.app.state.games.create = FakeGame
    wait_for(lambda: not client.app.state.runs.other_active())
    create(client)
