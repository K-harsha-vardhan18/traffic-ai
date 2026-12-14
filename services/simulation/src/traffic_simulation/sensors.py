"""Road sensors and queue estimates: all that controllers and ML may know (decision 0014).

Every incoming lane has two induction loops: ``advance``, just after the start of the lane,
and ``stop``, just before the stop line. Every few seconds each reports how many vehicles
passed, how long it was covered, and their mean speed (:class:`SensorReport`). Queues are not
measured; :class:`QueueEstimator` estimates them from those reports and the signal state.

This module never sees exact simulator state: no vehicle ids, positions or true queues.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping

SCHEMA_VERSION = "1.0.0"            # DetectorObservation and SignalObservation contracts
STOP, ADVANCE = "stop", "advance"
STOP_DISTANCE_M = 5.0               # before the stop line: also covers a car that stops short of it
# After the start of the lane. More than the longest vehicle (12 m): SUMO inserts a vehicle with its
# back at the start of the road, so a truck would appear on top of a closer sensor (decision 0015).
ADVANCE_OFFSET_M = 15.0
MIN_LANE_M = 30.0
INTERVAL_S = 5.0


# ---------------------------------------------------------------- placement

@dataclass(frozen=True)
class Detector:
    lane_id: str
    intersection_id: str
    position: str                   # "stop" or "advance"
    position_m: float               # from the start of the lane

    @property
    def detector_id(self) -> str:
        return f"{self.lane_id}:{self.position}"


def place_detectors(lanes: Mapping[str, str], lengths: Mapping[str, float]) -> tuple[Detector, ...]:
    """Both sensors for every incoming lane (lane id -> intersection id)."""
    detectors = []
    for lane, intersection in sorted(lanes.items()):
        length = lengths[lane]
        if length < MIN_LANE_M:
            raise ValueError(f"{lane}: {length:g} m is too short for two sensors (minimum {MIN_LANE_M:g} m)")
        detectors.append(Detector(lane, intersection, STOP, length - STOP_DISTANCE_M))
        detectors.append(Detector(lane, intersection, ADVANCE, ADVANCE_OFFSET_M))
    return tuple(detectors)


def interval_for(step_length_s: float) -> float:
    """The reporting interval: 5 s, rounded up to whole simulation steps."""
    return math.ceil(INTERVAL_S / step_length_s - 1e-9) * step_length_s


# ---------------------------------------------------------------- what controllers get

@dataclass(frozen=True)
class SensorReport:
    vehicle_count: int              # vehicles whose back passed the sensor in the interval
    occupancy_percent: float        # share of the interval the sensor was covered
    mean_speed_mps: float | None    # of the counted vehicles; None if there were none


@dataclass(frozen=True)
class LaneSensors:
    stop: SensorReport
    advance: SensorReport


@dataclass(frozen=True)
class LaneSignal:
    """The signal one lane sees at a moment (decision 0016)."""
    signal: str                     # "green", "yellow" or "red"
    time_in_signal_s: float         # since it last changed, or since the start of the run


def lane_signal(characters: Iterable[str]) -> str:
    """From the lane's characters of SUMO's signal state, one per movement: any green counts."""
    characters = set(characters)
    return "green" if characters & set("Gg") else "yellow" if characters & set("Yy") else "red"


@dataclass(frozen=True)
class QueueEstimate:
    """Estimated from sensors, not measured; see the error figures in decision 0014."""
    vehicles: int                   # on the lane between the two sensors
    queue: float                    # of those, standing in the queue


# ---------------------------------------------------------------- queue estimate

@dataclass(frozen=True)
class EstimatorParameters:
    """Chosen on training seeds (decision 0014)."""
    approach_speed_mps: float = 10.0    # from the advance sensor to the back of the queue
    jam_spacing_m: float = 7.5          # road used per queued car
    start_headway_s: float = 1.2        # on green, one more queued car starts moving this often
    blocked_after_s: float = 10.0       # green, sensor covered, nobody leaves: the exit is blocked
    clear_after_s: float = 10.0         # green, sensor free, nobody leaves: there is no queue


class QueueEstimator:
    """One lane. Cars are counted in at ``advance`` and out at ``stop``; a car joins the queue
    once it has had time to reach its back, and leaves it when the green wave of starting cars
    reaches it."""

    def __init__(self, distance_m: float, parameters: EstimatorParameters = EstimatorParameters()):
        """``distance_m``: between the two sensors."""
        self.p, self.distance_m = parameters, distance_m
        self._approaching: deque[float] = deque()   # arrival times of cars not yet at the queue
        self._joined = self._left = 0               # cars counted into the queue / out of the lane
        self._green_since: float | None = None
        self._left_at_green = 0
        self._blocked_s = self._clear_s = 0.0
        self.queue = 0.0

    @property
    def vehicles(self) -> int:
        return self._joined + len(self._approaching) - self._left

    def update(self, time_s: float, interval_s: float, sensors: LaneSensors, green: bool) -> QueueEstimate:
        """``time_s`` is the interval's end; ``green`` the lane's signal at that moment."""
        p, start = self.p, time_s - interval_s
        arrived, left = sensors.advance.vehicle_count, sensors.stop.vehicle_count
        self._approaching.extend(start + interval_s * (i + 0.5) / arrived for i in range(arrived))
        self._left += left
        travel_s = max(0.0, self.distance_m - self.queue * p.jam_spacing_m) / p.approach_speed_mps
        while self._approaching and (self._approaching[0] + travel_s <= time_s or self._joined < self._left):
            self._approaching.popleft()
            self._joined += 1
        self._joined = max(self._joined, self._left)    # more out than in: the advance sensor missed some

        started = self._left                            # cars of the queue that are moving or gone
        if green:
            if self._green_since is None:
                self._green_since, self._left_at_green = start, self._left - left
            idle, occupancy = left == 0, sensors.stop.occupancy_percent
            self._blocked_s = self._blocked_s + interval_s if idle and occupancy > 90 else 0.0
            self._clear_s = self._clear_s + interval_s if idle and occupancy < 1 else 0.0
            if self._blocked_s >= p.blocked_after_s:
                self._green_since, self._left_at_green = time_s, self._left
            started = max(started, self._left_at_green + (time_s - self._green_since) / p.start_headway_s)
            if self._clear_s >= p.clear_after_s:
                self._joined = self._left
        else:
            self._green_since = None
            self._blocked_s = self._clear_s = 0.0
        self.queue = min(max(0.0, self._joined - started), self.distance_m / p.jam_spacing_m)
        return QueueEstimate(self.vehicles, self.queue)


# ---------------------------------------------------------------- all sensors of a run

class SensorSystem:
    """Collects raw loop readings every step and publishes reports and estimates per interval."""

    def __init__(self, run_id: str, detectors: Iterable[Detector], signal_lanes: Mapping[str, list[str]],
                 step_length_s: float, emit: Callable[[dict[str, Any]], None] = lambda row: None,
                 emit_signal: Callable[[dict[str, Any]], None] = lambda row: None):
        """``signal_lanes``: intersection -> the incoming lane of each character of its signal state."""
        self.run_id, self.emit, self.emit_signal = run_id, emit, emit_signal
        self.detectors = tuple(detectors)
        self.interval_s = interval_for(step_length_s)
        self._steps_per_interval = round(self.interval_s / step_length_s)
        self._signal_lanes = signal_lanes
        self._last_step_s = 0.0
        self._signals: dict[str, tuple[str, float]] = {}    # lane -> (signal, since when)
        position = {d.detector_id: d.position_m for d in self.detectors}
        self._estimators = {d.lane_id: QueueEstimator(d.position_m - position[f"{d.lane_id}:{ADVANCE}"])
                            for d in self.detectors if d.position == STOP}
        self._reset()
        # The latest complete interval; empty before the first one ends.
        self.time_s: float | None = None
        self.reports: Mapping[str, LaneSensors] = MappingProxyType({})
        self.queues: Mapping[str, QueueEstimate] = MappingProxyType({})

    def _reset(self) -> None:
        self._steps = 0
        self._speeds: dict[str, list[float]] = {d.detector_id: [] for d in self.detectors}
        self._occupancy = {d.detector_id: 0.0 for d in self.detectors}

    def add_step(self, time_s: float, readings: Mapping[str, Mapping[str, Any]], signal_states: Mapping[str, str]) -> None:
        """``readings``: detector id -> {"passed_speeds_mps": [...], "occupancy_percent": x} for one step."""
        for detector_id, reading in readings.items():
            self._speeds[detector_id].extend(reading["passed_speeds_mps"])
            self._occupancy[detector_id] += reading["occupancy_percent"]
        self._update_signals(signal_states)
        self._last_step_s = time_s
        self._steps += 1
        if self._steps == self._steps_per_interval:
            self._publish(time_s)
            self._reset()

    def _update_signals(self, signal_states: Mapping[str, str]) -> None:
        for intersection, lanes in self._signal_lanes.items():
            characters: dict[str, list[str]] = {}
            for lane, character in zip(lanes, signal_states[intersection]):
                characters.setdefault(lane, []).append(character)
            for lane, seen in characters.items():
                signal = lane_signal(seen)
                if lane not in self._signals or self._signals[lane][0] != signal:
                    # The state holds for the whole step, so it changed at the step's start.
                    self._signals[lane] = (signal, self._last_step_s)

    def _publish(self, time_s: float) -> None:
        reports = {}
        for d in self.detectors:
            speeds = self._speeds[d.detector_id]
            reports[d.detector_id] = SensorReport(
                len(speeds), min(100.0, self._occupancy[d.detector_id] / self._steps),
                sum(speeds) / len(speeds) if speeds else None)
        signals = {lane: LaneSignal(signal, time_s - since) for lane, (signal, since) in self._signals.items()}
        green = {lane for lane, state in signals.items() if state.signal == "green"}
        lanes = {lane: LaneSensors(reports[f"{lane}:{STOP}"], reports[f"{lane}:{ADVANCE}"]) for lane in self._estimators}
        self.time_s = time_s
        self.reports = MappingProxyType(lanes)
        self.queues = MappingProxyType({lane: estimator.update(time_s, self.interval_s, lanes[lane], lane in green)
                                        for lane, estimator in self._estimators.items()})
        for d in self.detectors:
            report = reports[d.detector_id]
            self.emit({
                "schema_version": SCHEMA_VERSION, "run_id": self.run_id, "detector_id": d.detector_id,
                "lane_id": d.lane_id, "intersection_id": d.intersection_id, "position": d.position,
                "simulation_time_s": time_s, "interval_s": self.interval_s, "vehicle_count": report.vehicle_count,
                "occupancy_percent": report.occupancy_percent, "mean_speed_mps": report.mean_speed_mps,
            })
            if d.position == STOP and d.lane_id in signals:
                self.emit_signal({
                    "schema_version": SCHEMA_VERSION, "run_id": self.run_id, "lane_id": d.lane_id,
                    "intersection_id": d.intersection_id, "simulation_time_s": time_s,
                    "signal": signals[d.lane_id].signal, "time_in_signal_s": signals[d.lane_id].time_in_signal_s,
                })


# ---------------------------------------------------------------- contracts

def check_detector_observation(row: Mapping[str, Any]) -> None:
    """Domain rules JSON Schema cannot express; raises ValueError."""
    if row["detector_id"] != f"{row['lane_id']}:{row['position']}":
        raise ValueError(f"{row['detector_id']}: detector_id must be <lane_id>:<position>")
    if (row["mean_speed_mps"] is None) != (row["vehicle_count"] == 0):
        raise ValueError(f"{row['detector_id']}: mean_speed_mps must be null exactly when vehicle_count is 0")


def check_signal_observation(row: Mapping[str, Any]) -> None:
    """Domain rules JSON Schema cannot express; raises ValueError."""
    if row["time_in_signal_s"] > row["simulation_time_s"]:
        raise ValueError(f"{row['lane_id']}: time_in_signal_s cannot exceed simulation_time_s")


def _validator(name: str, check: Callable[[Mapping[str, Any]], None]) -> Callable[[Mapping[str, Any]], None]:
    from .observations import repository_root, validator
    schema = validator(repository_root() / f"packages/contracts/schemas/{name}.schema.json")

    def validate(row):
        schema(row)
        check(row)
    return validate


def detector_validator() -> Callable[[Mapping[str, Any]], None]:
    """Checks a DetectorObservation against the shared schema and the domain rules; raises on failure."""
    return _validator("DetectorObservation", check_detector_observation)


def signal_validator() -> Callable[[Mapping[str, Any]], None]:
    """Checks a SignalObservation against the shared schema and the domain rules; raises on failure."""
    return _validator("SignalObservation", check_signal_observation)
