"""HTTP API: health plus simulation run control (plan step 9, decision 0006).

Payloads are the shared contracts: SimulationRun 1.1.0 and SimulationCommand 1.1.0.
Errors: 404 unknown run, 409 invalid state or reused command_id, 422 invalid payload,
503 database not configured or unreachable.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import Body, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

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
        yield
        await run_in_threadpool(app.state.runs.shutdown)

    app = FastAPI(title="Predictive Traffic Management System", version="0.2.0", lifespan=lifespan)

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

    @app.get("/v1/runs/{run_id}")
    def get_run(request: Request, run_id: str) -> dict[str, Any]:
        return runs(request).get_run(run_id)

    @app.post("/v1/runs/{run_id}/commands", status_code=202)
    def command(request: Request, run_id: str, payload: Any = Body(...)) -> dict[str, Any]:
        """Apply a SimulationCommand (start, pause, resume, stop); returns the run after it."""
        return runs(request).handle_command(run_id, payload)

    return app


app = create_app()
