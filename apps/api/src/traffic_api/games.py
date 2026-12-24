"""Rounds of "Beat the AI" for the browser (plan step 25a, decision 0027).

A round lives in this process only: no database, and its files are deleted when it ends. The latest round is
kept, so its result and replay can be read until the next one is created. Contracts: GameRound, GameCommand
and GameUpdate 1.0.0. A round counts as an active run (TRAFFIC_MAX_ACTIVE_RUNS).
"""
from __future__ import annotations

import logging
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from traffic_ingestion.contracts import validate_contract
from traffic_ingestion.errors import ContractValidationError
from traffic_simulation.game import ROUND_S, SIDES, Game, PressRefused

from .live import LiveHub
from .runs import CommandRejected, InvalidPayload, RunManager, RunNotFound, ServiceUnavailable, canonical_uuid

log = logging.getLogger(__name__)

VERSION = "1.0.0"
OVER = frozenset({"completed", "abandoned", "failed"})
COUNTDOWN_S = 3.0           # from the browser's connection to the first second of the round
ALONE_S = 15.0              # without a browser for this long, a round is abandoned
SECOND_S = 1.0              # real seconds per simulated second at speed 1; tests play faster


class ManagedGame:
    def __init__(self, game_id: str, round_number: int, speed: int):
        self.game_id, self.round_number, self.speed = game_id, round_number, speed
        self.status, self.result, self.forecast_model = "ready", None, None
        self.hub = LiveHub()
        self.frames: dict[str, list[dict[str, Any]]] = {side: [] for side in SIDES}
        self.game: Game | None = None
        self.lock = threading.Lock()            # the game, the status and the frames
        self.commands: dict[str, dict[str, Any]] = {}
        self.stopped = threading.Event()        # abandoned: wakes the loop
        self.done = threading.Event()
        self._directory = tempfile.TemporaryDirectory(prefix="traffic-game-", ignore_cleanup_errors=True)

    @property
    def active(self) -> bool:
        return not self.done.is_set()

    def document(self) -> dict[str, Any]:
        with self.lock:
            return {"schema_version": VERSION, "game_id": self.game_id, "round_number": self.round_number, "speed": self.speed,
                    "duration_s": ROUND_S, "status": self.status, "forecast_model": self.forecast_model, "result": self.result}

    def start(self, create: Callable[[int, Path], Game]) -> None:
        """Runs the first minute, then waits for the browser in its own thread."""
        try:
            self.game = create(self.round_number, Path(self._directory.name))
            frames = self.game.start()
            self.forecast_model = self.game.forecast_model
            with self.lock:
                self._add(frames)
        except BaseException:
            self.status = "failed"
            self._clean_up()
            raise
        threading.Thread(target=self._loop, name=f"game-{self.game_id}", daemon=True).start()

    def _add(self, frames: dict[str, dict[str, Any]]) -> None:
        """Keeps both sides for the replay; only the player's side is sent during the round."""
        for side, frame in frames.items():
            self.frames[side].append({"schema_version": VERSION, "game_id": self.game_id, "sequence": len(self.frames[side]),
                                      "status": self.status, **frame})
        self.hub.publish(self.frames["player"][-1])

    def _end(self, status: str) -> None:
        """Sends the last picture again with the final status (under the lock)."""
        if self.status in OVER:
            return
        self.status = status
        if self.frames["player"]:               # none while the first minute is still being simulated
            self._add({side: {key: value for key, value in frames[-1].items() if key not in ("sequence", "status")}
                       for side, frames in self.frames.items()})

    def _loop(self) -> None:
        try:
            if self._wait_for_browser() and not self.stopped.wait(COUNTDOWN_S * SECOND_S):
                self._play()
        except BaseException:
            log.exception("game %s failed", self.game_id)
            with self.lock:
                self._end("failed")
        finally:
            self._clean_up()

    def _wait_for_browser(self) -> bool:
        deadline = time.monotonic() + ALONE_S
        while not self.hub.subscriber_count:
            if self.stopped.wait(0.05):
                return False
            if time.monotonic() > deadline:
                self.abandon()
                return False
        return True

    def _play(self) -> None:
        with self.lock:
            if self.status != "ready":
                return
            self.status = "running"
        second, seen, due = SECOND_S / self.speed, time.monotonic(), time.monotonic()
        while True:
            with self.lock:
                if self.status != "running":
                    return
                frames = self.game.step()
                if self.game.over:
                    self.status, self.result = "completed", self.game.result()
                self._add(frames)
                if self.status == "completed":
                    return
            now = time.monotonic()
            if self.hub.subscriber_count:
                seen = now
            elif now - seen > ALONE_S:
                self.abandon()
                return
            due = max(due + second, now - second)       # a slow second is not caught up in a burst
            if self.stopped.wait(max(0.0, due - now)):
                return

    def abandon(self) -> None:
        with self.lock:
            if self.status in OVER:
                raise CommandRejected(f"the round is {self.status}")
            self._end("abandoned")
        self.stopped.set()

    def end_green(self) -> None:
        with self.lock:
            if self.status != "running":
                raise CommandRejected(f"the round is {self.status}")
            try:
                self.game.end_green()
            except PressRefused as exc:
                raise CommandRejected(str(exc)) from exc

    def _clean_up(self) -> None:
        try:
            if self.game is not None:
                with self.lock:
                    self.game.close()
        except Exception:
            log.exception("game %s: could not stop its simulations", self.game_id)
        finally:
            self.game = None
            self._directory.cleanup()
            self.done.set()


class GameManager:
    def __init__(self, runs: RunManager, create: Callable[[int, Path], Game] = Game):
        self.runs, self.create = runs, create
        self._latest: ManagedGame | None = None
        runs.other_active = lambda: int(self._latest is not None and self._latest.active)

    def new_round(self, payload: Any) -> dict[str, Any]:
        try:
            validate_contract("GameRound.schema.json", payload)
        except ContractValidationError as exc:
            raise InvalidPayload(str(exc)) from exc
        if payload["status"] != "ready" or payload["result"] is not None or payload["forecast_model"] is not None:
            raise InvalidPayload("a new round must have status 'ready', forecast_model null and result null")
        if payload["duration_s"] != ROUND_S:
            raise InvalidPayload(f"a round lasts {ROUND_S} s")
        game_id = canonical_uuid(payload["game_id"])
        with self.runs.slot():
            if self._latest is not None and self._latest.active:
                raise CommandRejected("a round is already being played")
            if self._latest is not None and self._latest.game_id == game_id:
                raise CommandRejected("this game_id was already used")
            self._latest = managed = ManagedGame(game_id, payload["round_number"], payload["speed"])
        try:
            managed.start(self.create)
        except Exception as exc:
            log.exception("game %s could not start", game_id)
            raise ServiceUnavailable(f"the round could not start: {exc}") from exc
        return managed.document()

    def get(self, game_id: str) -> ManagedGame:
        latest = self._latest
        try:
            if latest is not None and canonical_uuid(game_id) == latest.game_id:
                return latest
        except ValueError:
            pass
        raise RunNotFound(f"round {game_id} does not exist (only the latest one is kept)")

    def handle_command(self, game_id: str, payload: Any) -> dict[str, Any]:
        try:
            validate_contract("GameCommand.schema.json", payload)
        except ContractValidationError as exc:
            raise InvalidPayload(str(exc)) from exc
        managed = self.get(game_id)
        if canonical_uuid(payload["game_id"]) != managed.game_id:
            raise InvalidPayload("the game_id in the path and in the body must match")
        command_id = canonical_uuid(payload["command_id"])
        earlier = managed.commands.setdefault(command_id, payload)
        if earlier is not payload:                       # sent twice: done once
            if earlier != payload:
                raise CommandRejected(f"command_id {command_id} was already used with different contents")
            return managed.document()
        try:
            managed.end_green() if payload["action"] == "end_green" else managed.abandon()
        except CommandRejected:
            managed.commands.pop(command_id, None)       # not done, so sending it again is not a repeat
            raise
        return managed.document()

    def replay(self, game_id: str) -> dict[str, list[dict[str, Any]]]:
        """Every GameUpdate of both sides, once the round is over: before that it would show the AI's signals."""
        managed = self.get(game_id)
        with managed.lock:
            if managed.status != "completed":
                raise CommandRejected(f"no replay: the round is {managed.status}")
            return {side: list(frames) for side, frames in managed.frames.items()}

    def shutdown(self, timeout_s: float = 30.0) -> None:
        latest = self._latest
        if latest is not None and latest.active:
            try:
                latest.abandon()
            except CommandRejected:
                pass
            latest.done.wait(timeout_s)
