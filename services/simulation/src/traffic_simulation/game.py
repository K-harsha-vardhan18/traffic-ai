"""One round of "Beat the AI" (plan step 25a, decision 0027).

A player and the predictive controller run the same junction with the same cars, second by second, in two
SUMO processes. The first minute runs under fixed signals on both sides, unseen and unscored.

    game = Game(round_number=17, directory=directory)
    first = game.start()              # {"player": frame, "ai": frame} at the start of the round
    while not game.over:
        game.end_green()              # whenever the player presses the button
        frames = game.step()
    game.result(); game.close()

The player decides when a green ends, within the limits of every controller. The game shows the cars' real
positions; no controller ever gets them. A round is a game, not an evaluation: it has its own seeds.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from .backend import TraCIBackend
from .controllers import Controller, GreenDurationCommand, Snapshot, create_controller, is_green_state
from .runner import Runner
from .scenario import Config, load_scenario, scheduled_vehicles
from .seeds import SPLITS

GAME_FILE = Path(__file__).parent / "game.yaml"
ROUNDS = SPLITS["game"]                 # round n has seed ROUNDS[n - 1]
WARM_UP_S = 60
ROUND_S = 180
AI = "predictive"
SIDES = ("player", "ai")
ROADS = {"N": "north", "E": "east", "S": "south", "W": "west"}      # first letter of a road's outer end
TYPES = {"truck": "truck", "bus": "bus"}                            # every other type is a car


class PressRefused(Exception):
    """The player cannot end a green now."""


def round_config(round_number: int) -> Config:
    if isinstance(round_number, bool) or not isinstance(round_number, int) or not 1 <= round_number <= len(ROUNDS):
        raise ValueError(f"round_number must be 1 to {len(ROUNDS)}")
    config = load_scenario(path=GAME_FILE, seed=ROUNDS[round_number - 1])
    assert config.duration == WARM_UP_S + ROUND_S
    return config


class GameBackend(TraCIBackend):
    """Also reads what the drawing and the live score need: every car's position and lost time."""

    def start(self, config: Config) -> None:
        super().start(config)
        self.middle = self.connection.junction.getPosition(self.junctions[0])
        self._due = {f"v{i}": time for i, (time, _, _) in enumerate(scheduled_vehicles(config))}
        self._lost: dict[str, float] = {}           # per car, while driving
        self._entry_wait = 0.0                      # of the cars that have entered
        self._kind: dict[str, tuple[str, float]] = {}

    def step(self) -> dict[str, Any]:
        from traci import constants as tc
        data = super().step()
        c = self.connection
        for car in data["departed"]:
            # The values the backend needs, plus position, direction and lost time.
            c.vehicle.subscribe(car, (tc.VAR_SPEED, tc.VAR_ROAD_ID, tc.VAR_LANEPOSITION, tc.VAR_DISTANCE, tc.VAR_ROUTE_INDEX,
                                      tc.VAR_POSITION, tc.VAR_ANGLE, tc.VAR_TIMELOSS))
            self._entry_wait += c.vehicle.getDepartDelay(car)
            self._kind[car] = (TYPES.get(c.vehicle.getTypeID(car), "car"), c.vehicle.getLength(car))
        cars = []
        for car, values in sorted(c.vehicle.getAllSubscriptionResults().items()):
            self._lost[car] = values[tc.VAR_TIMELOSS]
            (x, y), (kind, length) = values[tc.VAR_POSITION], self._kind[car]
            cars.append({"car_id": car, "x_m": round(x - self.middle[0], 1), "y_m": round(y - self.middle[1], 1),
                         "heading_deg": round(values[tc.VAR_ANGLE], 1), "length_m": length, "type": kind})
        waiting = c.simulation.getPendingVehicles()
        data["game"] = {"cars": cars, "waiting_to_enter": len(waiting),
                        "cars_due": sum(due <= data["time"] for due in self._due.values()),
                        # Lost while driving, plus the wait to enter of cars that have entered or are still waiting.
                        "delay_s": sum(self._lost.values()) + self._entry_wait
                                   + sum(max(0.0, data["time"] - self._due[car]) for car in waiting)}
        return data


class Player(Controller):
    """Keeps every green until the player ends it, or until the longest green."""
    name = "player"

    def __init__(self, config):
        super().__init__(config)
        self.pressed = False

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        commands = []
        for junction, signal in snapshot.signals.items():
            if not signal.is_green:
                self.pressed = False
                continue
            end = self.pressed and signal.time_in_phase_s >= self.config.min_green_s
            remaining = 0.0 if end else max(0.0, self.config.max_green_s - signal.time_in_phase_s)
            if abs(remaining - signal.remaining_s) > 0.5:
                commands.append(GreenDurationCommand(junction, remaining))
        return commands


class AfterWarmUp(Controller):
    """Fixed signals in the first minute, while the controller inside already watches its sensors."""
    name = "after_warm_up"

    def __init__(self, inside: Controller):
        super().__init__(inside.config)
        self.inside = inside

    def reset(self, network) -> None:
        self.inside.reset(network)

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        commands = self.inside.decide(snapshot)
        return commands if snapshot.time_s >= WARM_UP_S else []


class Game:
    def __init__(self, round_number: int, directory: Path, backend: Callable[[Path], Any] = GameBackend):
        self.config = config = round_config(round_number)
        ai = replace(config, controller=replace(config.controller, type=AI))
        # The player may end a green in any second, the AI decides every 5 s like in every run.
        player = replace(config, controller=replace(config.controller, interval_s=config.step_length))
        self.player = Player(player.controller)
        self.ai = create_controller(ai.controller)
        # Only here, and only for this junction: its forecast model was checked on it (decision 0027).
        self.ai.forecast_also_on = config.network
        self._runners = {side: Runner(own, backend(Path(directory) / side), lambda row: None, controller=AfterWarmUp(controller))
                         for side, own, controller in (("player", player, self.player), ("ai", ai, self.ai))}
        self._before = dict.fromkeys(SIDES, 0.0)    # delay before the round started
        self._last: dict[str, dict[str, Any]] = {}
        self.time_s = 0.0

    @property
    def over(self) -> bool:
        return self.time_s >= ROUND_S

    @property
    def forecast_model(self) -> str | None:
        return ((self.ai.report() or {}).get("forecast") or {}).get("model_version")

    def start(self) -> dict[str, dict[str, Any]]:
        """Starts both simulations and runs the first minute."""
        try:
            for runner in self._runners.values():
                runner.start()
                while runner.time < WARM_UP_S:
                    data = runner.step()
                self._last[self._side(runner)] = data
        except BaseException:
            self.close()
            raise
        self._before = {side: data["game"]["delay_s"] for side, data in self._last.items()}
        return self.frames()

    def _side(self, runner: Runner) -> str:
        return next(side for side, own in self._runners.items() if own is runner)

    def end_green(self) -> None:
        """The player's button. Too early: takes effect at the shortest green."""
        if self.over or not self._last:
            raise PressRefused("the round is not running")
        if not is_green_state(self._signal("player")["state"]):
            raise PressRefused("no road has green right now")
        self.player.pressed = True
        self._runners["player"].decide_now()        # not only after the next second

    def step(self) -> dict[str, dict[str, Any]]:
        """One second on both sides."""
        for side, runner in self._runners.items():
            self._last[side] = runner.step()
        self.time_s = self._runners["player"].time - WARM_UP_S
        return self.frames()

    # ------------------------------------------------------------ what the page shows

    def _signal(self, side: str) -> dict[str, Any]:
        (signal,) = self._last[side]["signals"].values()
        return signal

    def delays(self) -> dict[str, float]:
        """Total delay since the start of the round, per side."""
        return {side: max(0.0, round(self._last[side]["game"]["delay_s"] - self._before[side], 1)) for side in SIDES}

    def frames(self) -> dict[str, dict[str, Any]]:
        """Per side, the fields of a GameUpdate that describe the junction."""
        delays = self.delays()
        return {side: {"side": side, "time_s": self.time_s, "duration_s": ROUND_S, "signals": self._colours(side),
                       "green_s": self._signal(side)["spent"] if is_green_state(self._signal(side)["state"]) else None,
                       "delay_s": delays, "waiting_to_enter": self._last[side]["game"]["waiting_to_enter"],
                       "cars": self._last[side]["game"]["cars"]} for side in SIDES}

    def _colours(self, side: str) -> dict[str, str]:
        (lanes,), state = self._runners[side].backend.signal_lanes.values(), self._signal(side)["state"]
        seen: dict[str, set[str]] = {}
        for lane, letter in zip(lanes, state):
            seen.setdefault(ROADS[lane[0]], set()).add(letter.lower())
        return {road: "green" if "g" in letters else "yellow" if "y" in letters else "red" for road, letters in seen.items()}

    def result(self) -> dict[str, Any]:
        """The ``result`` of a GameRound; delays in whole seconds, equal is a draw."""
        if not self.over:
            raise RuntimeError("the round is not over")
        delays = {side: round(delay) for side, delay in self.delays().items()}
        winner = "draw" if delays["player"] == delays["ai"] else min(delays, key=delays.get)
        return {"winner": winner, **{side: {
            "total_delay_s": delays[side],
            "cars": self._last[side]["game"]["cars_due"],
            "cars_finished": self._runners[side].arrived} for side in SIDES}}

    def close(self) -> None:
        for runner in self._runners.values():
            runner.stop()
