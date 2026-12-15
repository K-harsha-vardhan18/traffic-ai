"""Live ingestion: follow a simulation run directory while it is being written.

The simulation process only appends TrafficObservation lines to
``observations.jsonl``; this follower runs in a separate process, so
PostgreSQL writes are asynchronous and never on the simulation's control path.

Run-directory protocol (written by ``traffic_simulation``):
- ``metadata.json`` appears (atomically) once SUMO has started; it carries the
  run UUID and the effective scenario config.
- ``observations.jsonl`` is appended and flushed every simulation step.
- ``forecasts.jsonl`` (optional, runs with live forecasts) is appended and
  flushed the same way; its TrafficForecasts are stored too (decision 0018).
- ``summary.json`` appears (atomically) only after both are closed, so its
  presence means no more lines will follow.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any, Callable

import psycopg

from .contracts import RUN_SCHEMA_VERSION
from .errors import IngestionError, JsonlError
from .repository import (
    get_run,
    ingest_forecasts,
    ingest_observations,
    register_run,
    store_run_metadata,
    update_run_status,
)

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


class JsonlTail:
    """Incrementally read complete lines appended to a JSONL file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset = 0
        self.line_number = 0
        self._partial = b""

    def read_new(self) -> list[dict[str, Any]]:
        """Return objects for newly completed lines; keep any unfinished line."""
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
        except FileNotFoundError:
            return []
        self.offset += len(chunk)
        data = self._partial + chunk
        *lines, self._partial = data.split(b"\n")
        rows = []
        for raw in lines:
            self.line_number += 1
            try:
                text = raw.decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise JsonlError(f"{self.path}:{self.line_number}: not valid UTF-8") from exc
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise JsonlError(f"{self.path}:{self.line_number}: invalid JSON: {exc.msg}") from exc
            if not isinstance(payload, dict):
                raise JsonlError(f"{self.path}:{self.line_number}: each line must be a JSON object")
            rows.append(payload)
        return rows

    @property
    def has_partial_line(self) -> bool:
        return bool(self._partial.strip())


@dataclass
class FollowProgress:
    run_id: str
    received: int = 0
    inserted: int = 0
    duplicates: int = 0
    batches: int = 0
    forecasts: int = 0                  # stored by this follower
    latest_simulation_time_s: float | None = None
    status: str = "running"


def _read_json(path: Path) -> Any | None:
    """Return parsed JSON, or None while the file does not exist yet."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _wait_for_metadata(run_dir: Path, timeout_s: float, poll_s: float, sleep, clock) -> dict[str, Any]:
    deadline = clock() + timeout_s
    while True:
        metadata = _read_json(run_dir / "metadata.json")
        if metadata is not None:
            return metadata
        summary = _read_json(run_dir / "summary.json")
        if summary is not None:
            raise IngestionError(
                f"run in {run_dir} ended before SUMO started "
                f"(status {summary.get('status')}): {summary.get('error')}"
            )
        if clock() >= deadline:
            raise IngestionError(f"no metadata.json in {run_dir} after {timeout_s:g} s; is the simulation running?")
        sleep(poll_s)


def _is_paused(conn: psycopg.Connection, run_id: str) -> bool:
    """Read the stored status, ending the read transaction so later reads see updates."""
    run = get_run(conn, run_id)
    conn.commit()
    return run is not None and run["status"] == "paused"


def _run_payload(metadata: dict[str, Any]) -> dict[str, Any]:
    try:
        config = metadata["config"]
        return {
            "schema_version": RUN_SCHEMA_VERSION,
            "run_id": metadata["run_id"],
            "scenario_id": config["scenario_id"],
            "controller_type": config["controller"]["type"],
            "seed": config["seed"],
            "duration_s": config["duration"],
            "step_length_s": config["step_length"],
            "status": "created",
        }
    except (KeyError, TypeError) as exc:
        raise IngestionError(f"metadata.json is missing {exc}") from exc


def follow_run(
    conn: psycopg.Connection,
    run_dir: str | Path,
    *,
    poll_interval_s: float = 0.5,
    batch_size: int = 1000,
    start_timeout_s: float = 60,
    idle_timeout_s: float = 120,
    explicit_schema_dir: str | None = None,
    on_batch: Callable[[FollowProgress], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> FollowProgress:
    """Register the run, stream its observations and forecasts into PostgreSQL, and record its outcome.

    Each batch is validated and committed on its own, so rows are queryable
    while the simulation is still running. Re-following a run is safe:
    already stored observations are counted as duplicates. If no new data and
    no summary arrive within ``idle_timeout_s``, the run is marked failed.
    """
    if batch_size < 1:
        raise IngestionError("batch_size must be at least 1")
    run_dir = Path(run_dir)
    metadata = _wait_for_metadata(run_dir, start_timeout_s, poll_interval_s, sleep, clock)
    run = _run_payload(metadata)
    run_id = run["run_id"]
    registration = register_run(conn, run, explicit_schema_dir)
    if registration.run["status"] == "created":
        update_run_status(conn, run_id, "running")
    conn.commit()

    progress = FollowProgress(run_id=run_id, status=get_run(conn, run_id)["status"])
    tail = JsonlTail(run_dir / "observations.jsonl")
    forecast_tail = JsonlTail(run_dir / "forecasts.jsonl")
    last_activity = clock()

    def ingest(rows):
        for start in range(0, len(rows), batch_size):
            chunk = rows[start:start + batch_size]
            try:
                result = ingest_observations(conn, chunk, run_id, explicit_schema_dir)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            progress.received += result.received
            progress.inserted += result.inserted
            progress.duplicates += result.duplicates
            progress.batches += 1
            progress.latest_simulation_time_s = max(row["simulation_time_s"] for row in chunk)
            if on_batch is not None:
                on_batch(progress)

    def store_forecasts(rows):
        for start in range(0, len(rows), batch_size):
            try:
                result = ingest_forecasts(conn, rows[start:start + batch_size], run_id, explicit_schema_dir)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            progress.forecasts += result.inserted

    while True:
        # Check for the summary BEFORE reading, so lines written just before it
        # are always picked up by the read that follows.
        summary = _read_json(run_dir / "summary.json")
        rows = tail.read_new()
        if rows:
            ingest(rows)
            last_activity = clock()
        store_forecasts(forecast_tail.read_new())
        if summary is not None:
            break
        if not rows and clock() - last_activity > idle_timeout_s and _is_paused(conn, run_id):
            # A paused run writes nothing by design; it is not idle (decision 0005).
            last_activity = clock()
        if not rows and clock() - last_activity > idle_timeout_s:
            update_run_status(conn, run_id, "failed")
            store_run_metadata(conn, run_id, str(run_dir), {
                "metadata": metadata,
                "follower_error": f"no new observations or summary for {idle_timeout_s:g} s",
            })
            conn.commit()
            progress.status = "failed"
            raise IngestionError(
                f"run {run_id}: no new observations or summary.json for {idle_timeout_s:g} s; marked failed"
            )
        if not rows:
            sleep(poll_interval_s)

    for finished in (tail, forecast_tail):
        if finished.has_partial_line:
            raise JsonlError(f"{finished.path}: last line is incomplete although the run has finished")
    status = summary.get("status")
    if status not in TERMINAL_STATUSES:
        raise IngestionError(f"summary.json has non-terminal status {status!r}")
    update_run_status(conn, run_id, status)
    store_run_metadata(conn, run_id, str(run_dir), {"metadata": metadata, "summary": summary})
    conn.commit()
    progress.status = status
    return progress
