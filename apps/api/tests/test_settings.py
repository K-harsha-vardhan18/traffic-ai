"""Settings and behaviour without a database (no PostgreSQL or SUMO needed)."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakeBackend, new_run
from traffic_api.main import create_app
from traffic_api.settings import Settings


def test_settings_from_env():
    settings = Settings.from_env({"DATABASE_URL": "postgresql://x", "TRAFFIC_RUNS_DIR": "/runs",
                                  "TRAFFIC_SIM_SPEED": "0", "TRAFFIC_MAX_ACTIVE_RUNS": "3",
                                  "TRAFFIC_KPI_WINDOW_S": "120"})
    assert settings == Settings("postgresql://x", Path("/runs"), 0.0, 3, 120.0)
    assert Settings.from_env({}) == Settings()


@pytest.mark.parametrize("env", [{"TRAFFIC_SIM_SPEED": "0.05"}, {"TRAFFIC_SIM_SPEED": "-1"},
                                 {"TRAFFIC_SIM_SPEED": "inf"}, {"TRAFFIC_MAX_ACTIVE_RUNS": "0"},
                                 {"TRAFFIC_KPI_WINDOW_S": "0"}, {"TRAFFIC_KPI_WINDOW_S": "nan"}])
def test_invalid_settings(env):
    with pytest.raises(ValueError):
        Settings.from_env(env)


def test_run_endpoints_need_a_database(tmp_path):
    with TestClient(create_app(Settings(runs_dir=tmp_path), FakeBackend)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        response = client.post("/v1/runs", json=new_run())
        assert response.status_code == 503
        assert "DATABASE_URL" in response.json()["detail"]
        assert client.get(f"/v1/runs/{uuid4()}").status_code == 503


def test_closing_a_socket_the_client_already_left_is_not_an_error():
    """Browsers (React dev mode) often drop a socket before the server's close arrives."""
    import asyncio
    from starlette.websockets import WebSocketDisconnect
    from traffic_api.main import _close

    class Gone:
        async def close(self, code, reason):
            raise WebSocketDisconnect(code=1006)

    asyncio.run(_close(Gone(), 4404, "run does not exist"))
