"""HTTP API: health, simulation run control (step 9, decision 0006) and live updates
over WebSockets (step 12, decision 0007), and rounds of the game (step 25a, decision 0027).

Payloads are the shared contracts: SimulationRun 1.2.0, SimulationCommand 1.1.0, ScenarioCatalog 1.0.0 and
SimulationUpdate 1.0.0, TrafficKpis 1.0.0 (decision 0010), ForecastReport 1.0.0 (decision 0018), and
GameRound, GameCommand and GameUpdate 1.0.0 (decision 0027).
Errors: 404 unknown run, 409 invalid state or reused command_id, 422 invalid payload,
503 database not configured or unreachable.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import Body, FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from .games import OVER, GameManager
from .live import TERMINAL, LiveHub
from .runs import CommandRejected, InvalidPayload, RunManager, RunNotFound, ServiceUnavailable
from .settings import Settings

ERROR_STATUS = {InvalidPayload: 422, RunNotFound: 404, CommandRejected: 409, ServiceUnavailable: 503}


def _default_backend(directory):
    from traffic_simulation.backend import TraCIBackend
    return TraCIBackend(directory)


def create_app(settings: Settings | None = None, backend_factory: Callable | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runs = RunManager(settings or Settings.from_env(), backend_factory or _default_backend)
        app.state.games = GameManager(app.state.runs)
        yield
        await run_in_threadpool(app.state.games.shutdown)
        await run_in_threadpool(app.state.runs.shutdown)

    app = FastAPI(title="Predictive Traffic Management System", version="0.2.0", lifespan=lifespan)

    # KPI reports reach several hundred KB for long runs; JSON compresses about tenfold.
    app.add_middleware(GZipMiddleware, minimum_size=4096)

    for error, status in ERROR_STATUS.items():
        async def handler(request: Request, exc: Exception, status: int = status) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=status)
        app.add_exception_handler(error, handler)

    def runs(request: Request) -> RunManager:
        return request.app.state.runs

    @app.get("/healthz")
    def health() -> dict[str, str]:
        """Process liveness only; does not claim database or pipeline readiness."""
        return {"status": "ok"}

    # Plain `def` endpoints run in FastAPI's thread pool, so starting SUMO or
    # waiting for a step lock never blocks the event loop.
    @app.post("/v1/runs", status_code=201)
    def create_run(request: Request, response: Response, payload: Any = Body(...)) -> dict[str, Any]:
        """Register a SimulationRun (status created). 201 if new, 200 if identical to an existing run."""
        run, created = runs(request).create_run(payload)
        if not created:
            response.status_code = 200
        return run

    @app.get("/v1/scenarios")
    def scenarios(request: Request) -> dict[str, Any]:
        """ScenarioCatalog 1.0.0: registered scenarios and controllers (decision 0008)."""
        return runs(request).catalog()

    @app.get("/v1/runs")
    def list_runs(request: Request, status: str | None = None, limit: int = 50) -> dict[str, Any]:
        """Recent SimulationRuns, newest first, and which of them this process controls."""
        return runs(request).list_runs(status=status, limit=limit)

    @app.get("/v1/runs/{run_id}")
    def get_run(request: Request, run_id: str) -> dict[str, Any]:
        return runs(request).get_run(run_id)

    @app.post("/v1/runs/{run_id}/commands", status_code=202)
    def command(request: Request, run_id: str, payload: Any = Body(...)) -> dict[str, Any]:
        """Apply a SimulationCommand (start, pause, resume, stop); returns the run after it."""
        return runs(request).handle_command(run_id, payload)

    @app.get("/v1/runs/{run_id}/kpis")
    def kpis(request: Request, run_id: str) -> dict[str, Any]:
        """TrafficKpis 1.0.0 (decision 0010): live from memory for a run this process controls,
        else the run's kpis.json. 404 unknown run, 409 no KPIs available."""
        return runs(request).kpis(run_id)

    @app.get("/v1/runs/{run_id}/forecasts")
    def forecasts(request: Request, run_id: str, horizon_s: float | None = None) -> dict[str, Any]:
        """ForecastReport 1.0.0 (decision 0018): predicted and real arrivals, for one horizon or all.
        Live from memory, else the run's forecast_report.json. 404 unknown run, 409 no forecasts
        (with the reason), 422 unknown horizon."""
        return runs(request).forecasts(run_id, horizon_s)

    @app.websocket("/v1/runs/{run_id}/live")
    async def live(websocket: WebSocket, run_id: str) -> None:
        """Push SimulationUpdate messages for a run that is live in this process (decision 0007).

        At most one message per LIVE_MIN_INTERVAL_S per client, latest first; the final
        (terminal) update is followed by close code 1000. Unknown run: 4404. Not live
        here (not started, finished, or owned by another process): 4409.
        """
        await websocket.accept()
        manager: RunManager = websocket.app.state.runs
        try:
            run = await run_in_threadpool(manager.get_run, run_id)
        except RunNotFound as exc:
            await _close(websocket, 4404, str(exc))
            return
        except ServiceUnavailable as exc:
            await _close(websocket, 1011, str(exc))
            return
        hub = manager.live_hub(run["run_id"])
        if hub is None:
            await _close(websocket, 4409, f"run is {run['status']} and not live in this API process")
            return
        await _stream(websocket, hub)

    # ------------------------------------------------------------ "Beat the AI" (decision 0027); no database

    def games(request: Request) -> GameManager:
        return request.app.state.games

    @app.post("/v1/games", status_code=201)
    def new_round(request: Request, payload: Any = Body(...)) -> dict[str, Any]:
        """Prepare a GameRound; it starts when a browser connects to /live. 409 while something else runs."""
        return games(request).new_round(payload)

    @app.get("/v1/games/{game_id}")
    def get_round(request: Request, game_id: str) -> dict[str, Any]:
        return games(request).get(game_id).document()

    @app.post("/v1/games/{game_id}/commands", status_code=202)
    def game_command(request: Request, game_id: str, payload: Any = Body(...)) -> dict[str, Any]:
        """Apply a GameCommand (end_green, abandon); 409 if it is not possible right now."""
        return games(request).handle_command(game_id, payload)

    @app.get("/v1/games/{game_id}/replay")
    def replay(request: Request, game_id: str) -> dict[str, Any]:
        """All GameUpdates of both sides; 409 until the round is completed."""
        return games(request).replay(game_id)

    @app.websocket("/v1/games/{game_id}/live")
    async def game_live(websocket: WebSocket, game_id: str) -> None:
        """Push the player's GameUpdates; close codes as for runs (4404 unknown, 4409 already over)."""
        await websocket.accept()
        try:
            managed = websocket.app.state.games.get(game_id)
        except RunNotFound as exc:
            await _close(websocket, 4404, str(exc))
            return
        if managed.status in OVER:
            await _close(websocket, 4409, f"the round is {managed.status}")
            return
        await _stream(websocket, managed.hub, OVER)

    return app


LIVE_MIN_INTERVAL_S = 0.1


async def _close(websocket: WebSocket, code: int, reason: str = "") -> None:
    """Close with a code; a client that already left (e.g. a browser reconnecting) is not an error."""
    try:
        await websocket.close(code, reason[:120])
    except (WebSocketDisconnect, RuntimeError):
        pass


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    """Client messages are ignored; returns when the client goes away."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


async def _stream(websocket: WebSocket, hub: LiveHub, final: frozenset[str] = TERMINAL) -> None:
    queue = hub.subscribe(asyncio.get_running_loop())
    disconnected = asyncio.create_task(_wait_for_disconnect(websocket))
    try:
        while True:
            next_update = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({next_update, disconnected}, return_when=asyncio.FIRST_COMPLETED)
            if next_update not in done:
                next_update.cancel()
                return
            update = next_update.result()
            await websocket.send_json(update)
            if update["status"] in final:
                await _close(websocket, 1000)
                return
            await asyncio.sleep(LIVE_MIN_INTERVAL_S)    # rate limit; newer updates replace older ones meanwhile
    except (WebSocketDisconnect, RuntimeError):
        return                                           # client went away mid-send
    finally:
        hub.unsubscribe(queue)
        disconnected.cancel()


app = create_app()
