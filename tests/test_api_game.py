"""Step 25a "Done when", without the browser: a whole round over HTTP and WebSocket with real SUMO."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api" / "tests")):
    if path not in sys.path:
        sys.path.insert(0, path)

from test_games_api import create, new_round, send, until_closed  # noqa: E402


def _sumo_available() -> bool:
    from traffic_simulation.backend import binary
    try:
        return bool(binary("sumo") and binary("netconvert"))
    except FileNotFoundError:
        return False


@pytest.mark.skipif(not _sumo_available(), reason="SUMO is not installed")
def test_a_whole_round_with_sumo(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from api_helpers import next_message
    from traffic_api import games
    from traffic_api.main import create_app
    from traffic_api.settings import Settings

    monkeypatch.setattr(games, "SECOND_S", 0.05)
    with TestClient(create_app(Settings(runs_dir=tmp_path))) as client:
        game_id = create(client, round_number=3, speed=2)
        with client.websocket_connect(f"/v1/games/{game_id}/live") as ws:
            first = next_message(ws)
            assert (first["time_s"], first["status"]) == (0, "ready") and first["cars"]
            assert client.post("/v1/games", json=new_round()).status_code == 409
            pressed = 0
            while (update := next_message(ws))["status"] != "completed":
                if (update["green_s"] or 0) >= 20:
                    pressed += send(client, game_id, "end_green").status_code == 202
            assert next_message(ws) == ("closed", 1000)
        assert pressed > 0
        done = client.get(f"/v1/games/{game_id}").json()
        assert (done["status"], done["forecast_model"]) == ("completed", "arrivals-2")
        assert done["result"]["player"]["cars"] == done["result"]["ai"]["cars"] > 0
        replay = client.get(f"/v1/games/{game_id}/replay").json()
        for side in ("player", "ai"):
            assert [frame["time_s"] for frame in replay[side]] == list(range(181))
            assert round(replay[side][-1]["delay_s"][side]) == done["result"][side]["total_delay_s"]
        greens = {frame["green_s"] for frame in replay["player"] if frame["green_s"] is not None}
        assert 20 <= max(greens) < 40               # the presses worked; left alone a green lasts 60 s
