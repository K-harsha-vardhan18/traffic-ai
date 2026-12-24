"""In-process control of simulation runs for the HTTP API (decision 0006).

Each started run gets two daemon threads in the API process:
- the **step loop** drives the Runner (SUMO itself is a separate process) and
  writes the run directory exactly like the CLI does;
- the **follower** (``traffic_ingestion.follow_run``) streams observations into
  PostgreSQL. Database writes therefore never sit on the step loop.

Commands follow decision 0005: a transition is applied to the in-memory runner
first, under the run's step lock, and only then stored. Commands for one run
are serialized, so a stored ``paused`` always means the runner is paused.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import json
import logging
import threading
import time
from typing import Any, Callable
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from traffic_forecasting.live import ForecastsUnavailable, LiveForecaster, create as create_forecaster
from traffic_forecasting.live import forecast_validator, report_validator
from traffic_forecasting.model import HORIZONS_S
from traffic_ingestion.contracts import validate_contract
from traffic_ingestion.errors import (
    ContractValidationError,
    DomainValidationError,
    InvalidRunStatusTransition,
    RunConflictError,
)
from traffic_ingestion.follow import follow_run
from traffic_ingestion.repository import get_run, list_runs, register_run, store_run_metadata, update_run_status
from traffic_ingestion.validation import validate_run
from traffic_simulation.controllers import controller_catalog, refuses_seed
from traffic_simulation.kpis import KpiCollector, kpi_validator
from traffic_simulation.live import LiveUpdates
from traffic_simulation.observations import validator
from traffic_simulation.rundir import row_writer, write_json_atomic
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import Config, load_scenario, scenario_catalog
from traffic_simulation.sensors import detector_validator, signal_validator
from traffic_simulation.spillback import SpillbackDetector, check_document as check_spillback

from .live import LiveHub
from .settings import Settings

log = logging.getLogger(__name__)

COMMAND_SCHEMA = "SimulationCommand.schema.json"
CATALOG_SCHEMA_VERSION = "1.0.0"
TERMINAL = frozenset({"completed", "failed", "cancelled"})
FOLLOWER_JOIN_S = 30.0


class InvalidPayload(Exception):
    """422: the payload breaks its contract or a domain rule."""


class RunNotFound(Exception):
    """404: no such run."""


class CommandRejected(Exception):
    """409: the command conflicts with the run's state or an earlier request."""


class ServiceUnavailable(Exception):
    """503: the database is not configured or not reachable."""


def canonical_uuid(value: str) -> str:
    return str(UUID(str(value)))


def config_for(run: dict[str, Any]) -> Config:
    """The effective scenario config of a SimulationRun (registered scenarios only)."""
    try:
        # The run's controller_type overrides the scenario's controller (decision 0008);
        # an unregistered name fails Config validation here, which is a 422.
        config = load_scenario(run["scenario_id"], seed=run["seed"], duration=run["duration_s"],
                               step_length=run["step_length_s"], controller_type=run["controller_type"])
    except ValueError as exc:
        raise InvalidPayload(str(exc)) from exc
    if config.gui:
        raise InvalidPayload("scenarios with gui: true cannot run in the API")
    # Refused when the run is created, not when it starts (change 3, decision 0023).
    refused = refuses_seed(config.controller.type, config.seed)
    if refused:
        raise InvalidPayload(refused)
    return config


class ManagedRun:
    def __init__(self, run_id: str, config: Config, settings: Settings, backend_factory: Callable,
                 connect: Callable[[], psycopg.Connection]):
        self.run_id, self.config, self.settings, self.connect = run_id, config, settings, connect
        self.directory = settings.runs_dir.resolve() / run_id
        self.backend = backend_factory(self.directory)
        self.runner: Runner | None = None
        self.step_lock = threading.Lock()
        self.resumed = threading.Event()
        self.done = threading.Event()
        self.loop_thread: threading.Thread | None = None
        self.follower_thread: threading.Thread | None = None
        self.follower_error: str | None = None
        self._files: list = []
        # Live updates (decision 0007): published to WebSocket clients and recorded in updates.jsonl.
        self.hub = LiveHub()
        self.live = LiveUpdates(run_id, self._publish)
        self._updates = None
        # Traffic KPIs (decisions 0009, 0010): served live and written to kpis.json.
        self.kpis: KpiCollector | None = None
        # Spillback events (decision 0013), written to spillback.json.
        self.spillback: SpillbackDetector | None = None
        # Arrival forecasts (decision 0018): forecasts.jsonl, and forecast_report.json at the end.
        self.forecaster: LiveForecaster | None = None
        self.no_forecasts: str | None = None            # why there is no forecaster

    @property
    def active(self) -> bool:
        return not self.done.is_set()

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Start SUMO and write metadata.json. Threads start later, in launch()."""
        self.directory.mkdir(parents=True, exist_ok=False)
        observations = (self.directory / "observations.jsonl").open("w", encoding="utf-8")
        diagnostics = (self.directory / "diagnostics.jsonl").open("w", encoding="utf-8")
        self._updates = (self.directory / "updates.jsonl").open("w", encoding="utf-8")
        detectors = (self.directory / "detectors.jsonl").open("w", encoding="utf-8")
        signals = (self.directory / "signals.jsonl").open("w", encoding="utf-8")
        self._forecasts = (self.directory / "forecasts.jsonl").open("w", encoding="utf-8")
        self._files = [observations, diagnostics, self._updates, detectors, signals, self._forecasts]
        # What the road sensors measured (DetectorObservation, decision 0014) and the signal each
        # lane saw (SignalObservation, decision 0016).
        self.runner = Runner(self.config, self.backend, validator(), row_writer(observations), row_writer(diagnostics),
                             run_id=self.run_id, after_step=self.live.after_step,
                             emit_detector=row_writer(detectors, detector_validator()),
                             emit_signal=row_writer(signals, signal_validator()))
        try:
            self.runner.start()
        except BaseException:
            self._write_summary()
            self.done.set()
            raise
        try:
            # Lanes are known once SUMO has started; no step has run yet.
            self.kpis = KpiCollector(self.backend.lanes, self.config.step_length,
                                     window_s=self.settings.kpi_window_s)
            self.spillback = SpillbackDetector.from_backend(self.backend, self.config.step_length)
        except BaseException:
            self.runner.stop()
            self._write_summary()
            self.done.set()
            raise
        self._start_forecasts()
        self.runner.after_step = self._after_step
        write_json_atomic(self.directory / "metadata.json", {
            "config": asdict(self.config), "run_id": self.run_id, **self.backend.metadata,
            "forecasts": {"model_version": self.forecaster.model.version if self.forecaster else None,
                          "unavailable": self.no_forecasts}})

    def _start_forecasts(self) -> None:
        """A run never fails because of its forecasts; it goes on without them."""
        try:
            self.forecaster = create_forecaster(self.config, self.run_id, self.backend.metadata,
                                                row_writer(self._forecasts, forecast_validator()))
        except ForecastsUnavailable as exc:
            self.no_forecasts = str(exc)
        except Exception as exc:
            log.exception("run %s: could not start forecasting", self.run_id)
            self.no_forecasts = f"forecasting could not start: {exc}"

    def launch(self) -> None:
        self.resumed.set()
        self.follower_thread = threading.Thread(target=self._follow, name=f"follow-{self.run_id}", daemon=True)
        self.loop_thread = threading.Thread(target=self._loop, name=f"run-{self.run_id}", daemon=True)
        self.follower_thread.start()
        self.loop_thread.start()

    def abort(self) -> None:
        """Stop a run whose start could not be stored; no threads are running yet."""
        with self.step_lock:
            self.runner.stop()
        self._write_summary()
        self.done.set()

    # ------------------------------------------------------------ commands (under the step lock)

    def pause(self) -> None:
        with self.step_lock:
            self._transition(self.runner.pause)
            self.resumed.clear()
            self.live.status_change(self.runner)

    def resume(self) -> None:
        with self.step_lock:
            self._transition(self.runner.resume)
            self.resumed.set()
            self.live.status_change(self.runner)

    def stop(self) -> None:
        with self.step_lock:
            self.runner.stop()
            self.resumed.set()
            if self.runner.state != "cancelled":
                raise CommandRejected(f"run already {self.runner.state}")
            self.live.status_change(self.runner)

    def _after_step(self, *step) -> None:
        self.live.after_step(*step)
        self.kpis.after_step(*step)
        self.spillback.after_step(*step)
        if self.forecaster is not None:
            try:
                self.forecaster.after_step(*step)
            except Exception as exc:
                log.exception("run %s: forecasting stopped", self.run_id)
                self.forecaster = None
                self.no_forecasts = f"forecasting stopped at t={self.runner.time:g} s: {exc}"

    def forecast_report(self, horizon_s: float | None = None) -> dict[str, Any] | None:
        """The ForecastReport so far, or None before the start and once it is in forecast_report.json.
        CommandRejected with the reason if the run gets no forecasts."""
        with self.step_lock:
            if self.no_forecasts is not None:
                raise CommandRejected(f"no forecasts for this run: {self.no_forecasts}")
            return self.forecaster.report(horizon_s) if self.forecaster is not None else None

    def kpi_document(self) -> dict[str, Any] | None:
        """The current TrafficKpis report (last window partial), or None before SUMO started."""
        with self.step_lock:
            return self.kpis.document(self.run_id) if self.kpis is not None else None

    def _publish(self, update: dict[str, Any]) -> None:
        # Record first, then fan out: every message a client sees is already in updates.jsonl. The flush
        # matters for the last one: a client may read the file as soon as the run has ended.
        if self._updates is not None and not self._updates.closed:
            self._updates.write(json.dumps(update, allow_nan=False) + "\n")
            self._updates.flush()
        self.hub.publish(update)

    def _transition(self, change: Callable[[], None]) -> None:
        try:
            change()
        except RuntimeError as exc:
            raise CommandRejected(f"run is {self.runner.state}: {exc}") from exc

    # ------------------------------------------------------------ threads

    def _loop(self) -> None:
        step_wall = self.config.step_length / self.settings.sim_speed if self.settings.sim_speed else 0.0
        deadline: float | None = None
        try:
            while True:
                with self.step_lock:
                    state = self.runner.state
                    if state == "running":
                        self.runner.step()
                        for handle in (self._files[0], self._forecasts):     # updates: see _publish
                            handle.flush()
                        state = self.runner.state
                if state == "paused":
                    deadline = None              # no catch-up burst after a resume
                    self.resumed.wait(0.5)
                    continue
                if state != "running":
                    break
                if step_wall:
                    now = time.monotonic()
                    deadline = max(deadline or now, now - step_wall) + step_wall
                    time.sleep(max(0.0, deadline - now))
        except BaseException:
            log.exception("run %s: step loop failed", self.run_id)
        finally:
            self._finish()

    def _follow(self) -> None:
        step_wall = self.config.step_length / self.settings.sim_speed if self.settings.sim_speed else 0.0
        try:
            with self.connect() as conn:
                follow_run(conn, self.directory, poll_interval_s=0.2, start_timeout_s=10,
                           idle_timeout_s=max(120.0, 10 * step_wall))
        except Exception as exc:
            self.follower_error = str(exc)
            log.exception("run %s: live ingestion failed", self.run_id)

    def _write_summary(self) -> None:
        # A run that failed mid-step has not announced it yet; clients get a terminal update.
        if self.runner.state in TERMINAL:
            with self.step_lock:
                self.live.status_change(self.runner)
        # summary.json only after observations.jsonl is closed (run-directory protocol).
        for handle in self._files:
            handle.close()
        # The reports, then summary.json last (run-directory protocol); a failure in one never
        # prevents the summary.
        try:
            document = self.kpi_document()
            if document is not None:
                kpi_validator()(document)
                write_json_atomic(self.directory / "kpis.json", document)
        except Exception:
            log.exception("run %s: could not write kpis.json", self.run_id)
        try:
            if self.spillback is not None:
                with self.step_lock:
                    document = self.spillback.document(self.run_id)
                check_spillback(document)
                write_json_atomic(self.directory / "spillback.json", document)
        except Exception:
            log.exception("run %s: could not write spillback.json", self.run_id)
        try:
            # What the controller says about its run (decision 0023).
            with self.step_lock:
                said = self.runner.controller.report()
            if said is not None:
                write_json_atomic(self.directory / "controller.json", said)
        except Exception:
            log.exception("run %s: could not write controller.json", self.run_id)
        try:
            if self.forecaster is not None:
                document = self.forecast_report()
                report_validator()(document)
                write_json_atomic(self.directory / "forecast_report.json", document)
        except Exception:
            log.exception("run %s: could not write forecast_report.json", self.run_id)
        with self.step_lock:
            self.forecaster = None      # the report is in the file now; frees the model
        write_json_atomic(self.directory / "summary.json", self.runner.summary())

    def _finish(self) -> None:
        try:
            self._write_summary()
            if self.follower_thread is not None:
                self.follower_thread.join(FOLLOWER_JOIN_S)
            # The follower records the outcome after storing every row; if it could
            # not, store the outcome here so the run never stays running forever.
            with self.connect() as conn:
                run = get_run(conn, self.run_id)
                if run is not None and run["status"] not in TERMINAL:
                    update_run_status(conn, self.run_id, self.runner.state)
                if self.follower_error:
                    store_run_metadata(conn, self.run_id, str(self.directory),
                                       {"summary": self.runner.summary(), "follower_error": self.follower_error})
        except Exception:
            log.exception("run %s: could not record the outcome", self.run_id)
        finally:
            self.done.set()

    def join(self, timeout: float) -> None:
        self.done.wait(timeout)


class RunManager:
    def __init__(self, settings: Settings, backend_factory: Callable):
        self.settings = settings
        self.backend_factory = backend_factory
        self._runs: dict[str, ManagedRun] = {}
        self._commands: dict[str, dict[str, Any]] = {}
        self._run_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        # Simulations outside the runs that count towards the same limit: a round of the game (decision 0027).
        self.other_active: Callable[[], int] = lambda: 0

    @contextmanager
    def slot(self):
        """Room for one more simulation, or CommandRejected; register it inside the ``with`` block."""
        with self._lock:
            active = sum(managed.active for managed in self._runs.values()) + self.other_active()
            if active >= self.settings.max_active_runs:
                raise CommandRejected(f"{active} run(s) already active; the limit is "
                                      f"{self.settings.max_active_runs} (TRAFFIC_MAX_ACTIVE_RUNS)")
            yield

    # ------------------------------------------------------------ database

    def connect(self) -> psycopg.Connection:
        if not self.settings.database_url:
            raise ServiceUnavailable("DATABASE_URL is not set; run endpoints need PostgreSQL")
        try:
            return psycopg.connect(self.settings.database_url, row_factory=dict_row)
        except psycopg.OperationalError as exc:
            raise ServiceUnavailable(f"database unavailable: {exc}") from exc

    def _set_status(self, run_id: str, status: str) -> None:
        try:
            with self.connect() as conn:
                update_run_status(conn, run_id, status)
        except InvalidRunStatusTransition as exc:
            raise CommandRejected(str(exc)) from exc

    # ------------------------------------------------------------ runs

    def create_run(self, payload: Any) -> tuple[dict[str, Any], bool]:
        try:
            data = validate_run(payload)
        except (ContractValidationError, DomainValidationError) as exc:
            raise InvalidPayload(str(exc)) from exc
        if data["status"] != "created":
            raise InvalidPayload("a new run must have status 'created'")
        config_for(data)
        try:
            with self.connect() as conn:
                registration = register_run(conn, data)
        except RunConflictError as exc:
            raise CommandRejected(str(exc)) from exc
        return registration.run, registration.created

    def catalog(self) -> dict[str, Any]:
        """ScenarioCatalog 1.0.0 (decision 0008), read from the registries on every call."""
        return {"schema_version": CATALOG_SCHEMA_VERSION, "scenarios": scenario_catalog(),
                "controllers": controller_catalog()}

    def list_runs(self, status: str | None = None, limit: int = 50) -> dict[str, Any]:
        """Recent runs, newest first, plus the ids of runs this process controls (decision 0008)."""
        if not 1 <= limit <= 200:
            raise InvalidPayload("limit must be between 1 and 200")
        try:
            with self.connect() as conn:
                runs = list_runs(conn, status=status, limit=limit)
        except DomainValidationError as exc:
            raise InvalidPayload(str(exc)) from exc
        with self._lock:
            live = sorted(run_id for run_id, managed in self._runs.items() if managed.active and managed.runner is not None)
        return {"runs": runs, "live_run_ids": live}

    def get_run(self, run_id: str) -> dict[str, Any]:
        try:
            run_id = canonical_uuid(run_id)
        except ValueError as exc:
            raise RunNotFound(f"run {run_id} does not exist") from exc
        with self.connect() as conn:
            run = get_run(conn, run_id)
        if run is None:
            raise RunNotFound(f"run {run_id} does not exist")
        return run

    # ------------------------------------------------------------ commands

    def handle_command(self, path_run_id: str, payload: Any) -> dict[str, Any]:
        try:
            validate_contract(COMMAND_SCHEMA, payload)
        except ContractValidationError as exc:
            raise InvalidPayload(str(exc)) from exc
        command = {**payload, "run_id": canonical_uuid(payload["run_id"]),
                   "command_id": canonical_uuid(payload["command_id"])}
        try:
            path_run_id = canonical_uuid(path_run_id)
        except ValueError as exc:
            raise RunNotFound(f"run {path_run_id} does not exist") from exc
        if command["run_id"] != path_run_id:
            raise InvalidPayload("the run_id in the path and in the body must match")
        run_id = path_run_id

        with self._run_lock(run_id):
            # Checked under the run lock, so a concurrent duplicate cannot run twice.
            if self._repeat(command):
                return self.get_run(run_id)
            run = self.get_run(run_id)
            action = command["action"]
            if action == "start":
                self._start(run)
            elif action == "stop":
                self._stop(run)
            else:
                self._pause_or_resume(run, action)
            with self._lock:
                self._commands[command["command_id"]] = command
        return self.get_run(run_id)

    def _repeat(self, command: dict[str, Any]) -> bool:
        with self._lock:
            earlier = self._commands.get(command["command_id"])
        if earlier is None:
            return False
        if earlier != command:
            raise CommandRejected(f"command_id {command['command_id']} was already used with different contents")
        return True

    def _run_lock(self, run_id: str) -> threading.Lock:
        with self._lock:
            return self._run_locks.setdefault(run_id, threading.Lock())

    def kpis(self, run_id: str) -> dict[str, Any]:
        """TrafficKpis for a run (decision 0010): live from memory, else the run's kpis.json."""
        run = self.get_run(run_id)
        run_id = run["run_id"]
        with self._lock:
            managed = self._runs.get(run_id)
        if managed is not None and managed.active:
            document = managed.kpi_document()
            if document is None:
                raise CommandRejected("the run has no KPIs yet")
            return document
        path = self.settings.runs_dir.resolve() / run_id / "kpis.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        if run["status"] == "created":
            raise CommandRejected("the run has not started; it has no KPIs yet")
        raise CommandRejected("no KPIs for this run: it is not live in this API process and has no kpis.json "
                              "(runs from before step 15 have none)")

    def forecasts(self, run_id: str, horizon_s: float | None = None) -> dict[str, Any]:
        """ForecastReport for a run (decision 0018): live from memory, else its forecast_report.json."""
        if horizon_s not in (None, *HORIZONS_S):
            raise InvalidPayload(f"horizon_s must be one of {', '.join(map(str, HORIZONS_S))}")
        run = self.get_run(run_id)
        run_id = run["run_id"]
        with self._lock:
            managed = self._runs.get(run_id)
        report = managed.forecast_report(horizon_s) if managed is not None else None
        if report is not None:
            return report
        if run["status"] == "created":
            raise CommandRejected("the run has not started; it has no forecasts yet")
        directory = self.settings.runs_dir.resolve() / run_id
        path = directory / "forecast_report.json"
        if path.is_file():
            report = json.loads(path.read_text(encoding="utf-8"))
            report["horizons"] = [entry for entry in report["horizons"] if horizon_s in (None, entry["horizon_s"])]
            return report
        reason = None
        if (directory / "metadata.json").is_file():
            metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
            reason = metadata.get("forecasts", {}).get("unavailable")
        raise CommandRejected("no forecasts for this run: " + (
            reason or "it has no forecast_report.json (it is not live in this API process, forecasting stopped "
                      "early, or it is from before step 20)"))

    def live_hub(self, run_id: str) -> LiveHub | None:
        """The update hub of a run that is live in this process, else None (decision 0007)."""
        with self._lock:
            managed = self._runs.get(run_id)
        return managed.hub if managed is not None and managed.active and managed.runner is not None else None

    def _owned(self, run: dict[str, Any]) -> ManagedRun:
        if run["status"] in TERMINAL:
            raise CommandRejected(f"run is {run['status']}")
        with self._lock:
            managed = self._runs.get(run["run_id"])
        if managed is None or not managed.active:
            raise CommandRejected("run is not controlled by this API process")
        return managed

    def _start(self, run: dict[str, Any]) -> None:
        run_id = run["run_id"]
        if run["status"] != "created":
            raise CommandRejected(f"start requires a created run; run is {run['status']}")
        config = config_for(run)
        if run_id in self._runs:                    # commands for one run are serialized
            raise CommandRejected("run was already started")
        with self.slot():
            managed = ManagedRun(run_id, config, self.settings, self.backend_factory, self.connect)
            self._runs[run_id] = managed
        try:
            managed.start()
        except Exception as exc:
            log.exception("run %s: start failed", run_id)
            managed.done.set()          # never counts as active
            # The command was accepted; the run failed. Record why.
            with self.connect() as conn:
                update_run_status(conn, run_id, "failed")
                store_run_metadata(conn, run_id, str(managed.directory), {"api_error": f"start failed: {exc}"})
            return
        try:
            self._set_status(run_id, "running")
        except Exception:
            managed.abort()
            raise
        managed.launch()

    def _pause_or_resume(self, run: dict[str, Any], action: str) -> None:
        managed = self._owned(run)
        apply, undo, status = ((managed.pause, managed.resume, "paused") if action == "pause"
                               else (managed.resume, managed.pause, "running"))
        apply()
        try:
            self._set_status(run["run_id"], status)
        except Exception:
            undo()
            raise

    def _stop(self, run: dict[str, Any]) -> None:
        with self._lock:
            managed = self._runs.get(run["run_id"])
        if run["status"] == "created" and managed is None:
            self._set_status(run["run_id"], "cancelled")      # never started
            return
        self._owned(run).stop()
        self._set_status(run["run_id"], "cancelled")

    def shutdown(self, timeout_s: float = 30.0) -> None:
        """Cancel active runs when the API stops; their threads record the outcome."""
        with self._lock:
            runs = [managed for managed in self._runs.values() if managed.active]
        for managed in runs:
            try:
                managed.stop()
            except Exception:
                pass
        for managed in runs:
            managed.join(timeout_s)
