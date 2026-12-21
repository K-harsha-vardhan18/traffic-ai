"""The controllers that the predictive one is compared with (decision 0020).

``webster``, ``reactive`` and ``max_pressure`` decide from sensors and fixed facts only, like every
controller here (decision 0014). ``actuated`` is SUMO's own control: the backend compiles the network
with its signal program, and this class only names it.

Their settings were tuned on tuning seeds (``python -m traffic_simulation.tune``) and are in
baselines.json, together with the scores. ``ControllerConfig.settings`` replaces them for one run.
"""
from __future__ import annotations

from abc import abstractmethod
from functools import lru_cache
import json
import math
from pathlib import Path
from typing import Any, Mapping

from .controllers import (
    Controller, ControllerConfig, GreenDurationCommand, NetworkInfo, Snapshot, controller_class, is_green_state, register)

SETTINGS_FILE = Path(__file__).parent / "baselines.json"
SETTINGS_FORMAT = "traffic-ai/baselines@1"
# How fast queues leave on green, in cars per second, measured for decision 0019: a lane with priority,
# and a lane on which the first car that must give way holds up the others.
PRIORITY_RATE, YIELDING_RATE = 0.42, 0.19
START_DELAY_S = 1.0
BUSIEST = 0.95                      # Webster's formula has no answer at 100% of the capacity


@lru_cache(maxsize=1)
def _tuned() -> dict[str, Any]:
    document = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    if document["format"] != SETTINGS_FORMAT:
        raise ValueError(f"{SETTINGS_FILE}: made by another version")
    return document["settings"]


def settings_of(config: ControllerConfig) -> dict[str, float]:
    """The settings a controller runs with: its own, or the tuned ones. Empty for ``fixed_time``."""
    if config.type not in GRID_KEYS:
        return controller_class(config.type).settings_of(config)
    expected = GRID_KEYS[config.type]
    settings = dict(config.settings) if config.settings is not None else dict(_tuned()[config.type])
    if set(settings) != expected:
        raise ValueError(f"controller {config.type}: settings must be {sorted(expected)}, not {sorted(settings)}")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in settings.values()):
        raise ValueError(f"controller {config.type}: settings must be numbers, 0 or more")
    return settings


# Which settings each controller has; their meaning is explained in its class.
GRID_KEYS: dict[str, set[str]] = {
    "webster": {"traffic_factor"}, "reactive": {"queue_gone_at", "busy_from"},
    "max_pressure": {"shortest_green_s", "switch_factor"}, "actuated": {"shortest_green_s", "longest_gap_s"}}


# ---------------------------------------------------------------- fixed facts about the signals

class Junction:
    """The green phases of one intersection and the lanes each of them serves."""

    def __init__(self, facts: Mapping[str, Any]):
        self.states = [phase["state"] for phase in facts["phases"]]
        self.durations = [phase["duration_s"] for phase in facts["phases"]]
        self.greens = [i for i, state in enumerate(self.states) if is_green_state(state)]
        if not self.greens:
            raise ValueError("an intersection without a green phase")
        # Movements that some route uses, by lane.
        self.movements: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
        for index, movement in enumerate(facts["movements"]):
            if movement["share"] > 0:
                self.movements.setdefault(movement["lane_id"], []).append((index, movement))
        self.served = {i: sorted(lane for lane, own in self.movements.items() if any(self.states[i][k] in "Gg" for k, _ in own))
                       for i in self.greens}

    def giving_way(self, phase: int, lane: str) -> float:
        """The share of the lane's cars that must give way on this green."""
        return sum(m["share"] for k, m in self.movements[lane] if self.states[phase][k] == "g")

    def has_priority(self, phase: int, lane: str) -> bool:
        """Some of the lane's cars may go on this green without giving way."""
        return any(self.states[phase][k] == "G" for k, _ in self.movements[lane])


def _junctions(network: NetworkInfo) -> dict[str, Junction]:
    if not network.signals:
        raise ValueError("this controller needs the phases and movements of the network")
    return {junction: Junction(facts) for junction, facts in sorted(network.signals.items())}


# ---------------------------------------------------------------- Webster

def saturation_vph(giving_way: float, green_s: float = 30.0) -> float:
    """Cars per hour of green that can leave a lane with a long queue."""
    if giving_way <= 0:
        return 3600 * PRIORITY_RATE
    usable = green_s - START_DELAY_S
    first = min((1 - giving_way) / giving_way, PRIORITY_RATE * usable)     # before the first car that gives way
    return 3600 * (first + YIELDING_RATE * (usable - first / PRIORITY_RATE)) / usable


def webster_greens(junction: Junction, flows_vph: Mapping[str, float], shortest_s: float, longest_s: float) -> dict[int, int]:
    """Whole seconds of green per green phase, from Webster's formula for the cycle with the least delay."""
    # A lane that has a green of its own (a left-turn lane, decision 0024) counts there, not also where it
    # may only turn when the oncoming road is clear.
    def counted(i: int, lane: str) -> bool:
        return junction.has_priority(i, lane) or not any(junction.has_priority(j, lane) for j in junction.greens)

    needed = {i: max([flows_vph.get(lane, 0.0) / saturation_vph(junction.giving_way(i, lane)) for lane in lanes if counted(i, lane)],
                     default=0.0)
              for i, lanes in junction.served.items()}
    lost = sum(d for i, d in enumerate(junction.durations) if i not in junction.greens) + START_DELAY_S * len(junction.greens)
    total = sum(needed.values())
    cycle = (1.5 * lost + 5) / (1 - min(total, BUSIEST))
    share = {i: needed[i] / total if total else 1 / len(needed) for i in needed}
    greens = {i: (cycle - lost) * share[i] + START_DELAY_S for i in needed}
    # Too long for the limits: shorten all of them alike, so that the split stays the same.
    factor = min(1.0, longest_s / max(greens.values()))
    return {i: round(min(longest_s, max(shortest_s, green * factor))) for i, green in greens.items()}


@register
class WebsterController(Controller):
    """Fixed green times per junction, calculated with Webster's formula from the scenario's average traffic."""

    # ``traffic_factor``: the average traffic is multiplied by this, as a margin for the peak.
    name = "webster"

    def reset(self, network: NetworkInfo) -> None:
        super().reset(network)
        factor = settings_of(self.config)["traffic_factor"]
        flows = {lane: factor * flow for lane, flow in network.average_vph.items()}
        self.greens = {j: webster_greens(junction, flows, self.config.min_green_s, self.config.max_green_s)
                       for j, junction in _junctions(network).items()}
        self._set: set[str] = set()         # intersections whose current green already has its length

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        commands = []
        for intersection, signal in sorted(snapshot.signals.items()):
            if not signal.is_green:
                self._set.discard(intersection)
            elif intersection not in self._set:
                self._set.add(intersection)
                length = self.greens[intersection][signal.phase_index]
                commands.append(GreenDurationCommand(intersection, max(0.0, length - signal.time_in_phase_s)))
        return commands


# ---------------------------------------------------------------- keep or switch

class KeepOrSwitch(Controller):
    """At every decision, each intersection keeps its green or ends it."""

    def reset(self, network: NetworkInfo) -> None:
        super().reset(network)
        self.settings = settings_of(self.config)
        self.junctions = _junctions(network)

    @property
    def shortest_green_s(self) -> float:
        return min(self.config.max_green_s, max(self.config.min_green_s, self.settings.get("shortest_green_s", 0)))

    @abstractmethod
    def wants_to_switch(self, snapshot: Snapshot, junction: Junction, phase: int) -> bool:
        """Only asked when there is sensor data, and the green is neither too short nor too long."""

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        commands = []
        for intersection, signal in sorted(snapshot.signals.items()):
            if not signal.is_green:
                continue
            spent = signal.time_in_phase_s
            switch = spent >= self.shortest_green_s and bool(snapshot.queues) and self.wants_to_switch(
                snapshot, self.junctions[intersection], signal.phase_index)
            # Keeping means: until after the next decision, which then keeps or ends it again, and
            # never less than the shortest green.
            keep_s = max(self.config.interval_s + 1, self.shortest_green_s - spent)
            commands.append(GreenDurationCommand(intersection, 0.0 if switch else max(0.0, min(keep_s, self.config.max_green_s - spent))))
        return commands


@register
class ReactiveController(KeepOrSwitch):
    """Keeps a green until its queue is gone and hardly any car comes, then switches if somebody waits."""

    # ``queue_gone_at``: cars; ``busy_from``: cars per sensor interval at a stop line that keep the green.
    name = "reactive"

    def wants_to_switch(self, snapshot: Snapshot, junction: Junction, phase: int) -> bool:
        own = junction.served[phase]
        others = {lane for i, lanes in junction.served.items() if i != phase for lane in lanes} - set(own)
        longest = lambda lanes: max((snapshot.queues[lane].queue for lane in lanes), default=0.0)
        busy = any(snapshot.sensors[lane].stop.vehicle_count >= self.settings["busy_from"] for lane in own)
        return longest(others) >= 1 and longest(own) <= self.settings["queue_gone_at"] and not busy


@register
class MaxPressureController(KeepOrSwitch):
    """Switches when another direction has clearly more pressure: cars waiting, minus cars on the roads ahead."""

    # ``switch_factor``: how many times the own pressure the other one must be; switching costs time.
    name = "max_pressure"

    def pressure(self, snapshot: Snapshot, junction: Junction, phase: int) -> float:
        total = 0.0
        for lane in junction.served[phase]:
            # Roads that leave the network have no sensors and always have room.
            ahead = sum(m["share"] * snapshot.queues[m["exit_lane_id"]].vehicles for _, m in junction.movements[lane]
                        if m["exit_lane_id"] in snapshot.queues)
            rate = YIELDING_RATE if junction.giving_way(phase, lane) > 0 else PRIORITY_RATE
            total += rate * max(0.0, snapshot.queues[lane].vehicles - ahead)
        return total

    def wants_to_switch(self, snapshot: Snapshot, junction: Junction, phase: int) -> bool:
        other = max((self.pressure(snapshot, junction, i) for i in junction.greens if i != phase), default=0.0)
        return other > self.settings["switch_factor"] * self.pressure(snapshot, junction, phase)


# ---------------------------------------------------------------- SUMO's own control

@register
class ActuatedController(Controller):
    """SUMO's built-in actuated control: keeps a green while the gaps between cars are short."""

    # ``longest_gap_s``: seconds between two cars after which the green ends. SUMO has its own sensors for
    # this, and decides in every step.
    name = "actuated"

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        return []


def signal_program(config: ControllerConfig) -> dict[str, float] | None:
    """For the backend: the limits of SUMO's actuated program, or None for the fixed one."""
    if config.type != ActuatedController.name:
        return None
    settings = settings_of(config)
    shortest = min(config.max_green_s, max(config.min_green_s, settings["shortest_green_s"]))
    if any(abs(x - round(x)) > 1e-9 for x in (shortest, config.max_green_s)):
        raise ValueError("actuated control needs limits in whole seconds")
    return {"shortest_green_s": round(shortest), "longest_green_s": round(config.max_green_s), "longest_gap_s": settings["longest_gap_s"]}
