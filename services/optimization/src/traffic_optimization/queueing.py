"""The queueing model (decision 0019): how many cars wait on each road under a given signal plan.

    network = Network.from_metadata(metadata)            # road and signal facts of a run
    prediction = QueueModel(network).predict(start, plan, arrivals)

It moves forward in steps of 1 s. Numbers of cars are expected values, so they may be fractions.
For every incoming lane, cars arrive at the ``advance`` sensor, drive to the back of the queue, and
leave on green at the lane's rate. A road holds a limited number of cars; when the road behind the
junction is full, nobody enters it and the cars behind wait. A road between junctions is full with fewer
cars than standing cars would need, because its front moves off before its back stands (decision 0022).

The model knows nothing about SUMO and never reads true values: it gets what sensors, forecasts and
fixed road facts provide.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

PARAMETERS_FILE = Path(__file__).parent / "parameters.json"
PARAMETERS_FORMAT = "traffic-ai/queueing-parameters@1"
EPSILON = 1e-9


# ---------------------------------------------------------------- what the model knows

@dataclass(frozen=True)
class Parameters:
    """These defaults are only where fitting starts. The values measured on training seeds are in
    parameters.json, see :func:`load_parameters` (``python -m traffic_optimization.check --fit``)."""
    drive_speed_mps: float = 12.0       # from the advance sensor to the back of the queue
    start_delay_s: int = 1              # of green, before the first car moves
    priority_rate: float = 0.40         # cars per second of green, when they need not give way
    yielding_rate: float = 0.17         # the same for a lane held up by cars that must give way
    # Such a lane empties faster until the first car that must give way is in front. This is the part of
    # the cars expected before it that really gets through (decision 0021).
    head_start: float = 1.0
    yellow_rate: float = 0.15           # cars per second of yellow
    jam_spacing_m: float = 7.5          # road used per standing car (decision 0013)
    # Road per car on a road between junctions at the moment it is full (decision 0022). Measured, not fitted.
    blocking_spacing_m: float = 7.5
    crossing_s: int = 4                 # from a stop line to the next road's advance sensor

    def __post_init__(self):
        for name in ("drive_speed_mps", "priority_rate", "yielding_rate", "jam_spacing_m", "blocking_spacing_m"):
            if not getattr(self, name) > 0:
                raise ValueError(f"{name} must be positive")
        if not 0 <= self.head_start <= 1:
            raise ValueError("head_start must lie between 0 and 1")
        if self.yellow_rate < 0 or any(not isinstance(v, int) or v < 0 for v in (self.start_delay_s, self.crossing_s)):
            raise ValueError("yellow_rate must not be negative; delays must be whole seconds, 0 or more")


@dataclass(frozen=True)
class Movement:
    signal: int                         # index of its character in the intersection's signal state
    share: float                        # of the lane's cars
    exit_lane: str | None               # a lane of the network, or None if it leads out of it


@dataclass(frozen=True)
class Lane:
    id: str
    intersection_id: str
    length_m: float
    distance_m: float                   # between the advance and the stop sensor
    movements: tuple[Movement, ...]

    def __post_init__(self):
        if not self.movements or abs(sum(m.share for m in self.movements) - 1) > 1e-6 or any(m.share < 0 for m in self.movements):
            raise ValueError(f"{self.id}: the shares of its movements must add up to 1")
        if not 0 < self.distance_m <= self.length_m:
            raise ValueError(f"{self.id}: the sensors must lie on the lane")


@dataclass(frozen=True)
class Network:
    lanes: Mapping[str, Lane]

    def __post_init__(self):
        for lane in self.lanes.values():
            for movement in lane.movements:
                if movement.exit_lane is not None and movement.exit_lane not in self.lanes:
                    raise ValueError(f"{lane.id}: unknown exit lane {movement.exit_lane}")

    @classmethod
    def from_metadata(cls, metadata: Mapping[str, Any], sensor_margin_m: float = 20.0) -> "Network":
        """From a run's ``lanes`` and ``signals`` facts. ``sensor_margin_m``: how far the two sensors
        are from the ends of the lane together (15 m and 5 m, decisions 0014 and 0015)."""
        facts, movements = metadata["lanes"], {}
        for junction in metadata["signals"].values():
            for index, m in enumerate(junction["movements"]):
                exit_lane = m["exit_lane_id"] if m["exit_lane_id"] in facts else None
                movements.setdefault(m["lane_id"], []).append(Movement(index, m["share"], exit_lane))
        lanes = {}
        for lane, fact in sorted(facts.items()):
            own = movements[lane]
            if not any(m.share for m in own):       # no route uses this lane
                own = [Movement(m.signal, 1 / len(own), m.exit_lane) for m in own]
            lanes[lane] = Lane(lane, fact["intersection_id"], fact["length_m"], fact["length_m"] - sensor_margin_m, tuple(own))
        return cls(lanes)

    @property
    def intersections(self) -> list[str]:
        return sorted({lane.intersection_id for lane in self.lanes.values()})

    def feeders(self, lane_id: str) -> list[str]:
        return sorted(lane.id for lane in self.lanes.values() if any(m.exit_lane == lane_id and m.share for m in lane.movements))

    def storage(self, lane_id: str, parameters: Parameters) -> float:
        """Cars on the lane when it is full. Cars that do not fit on a road from outside wait outside, and
        the model counts them too; a full road between junctions holds up the junction before it."""
        lane = self.lanes[lane_id]
        return lane.length_m / (parameters.blocking_spacing_m if self.feeders(lane_id) else parameters.jam_spacing_m)


@dataclass(frozen=True)
class LaneStart:
    """What is known about a lane now."""
    vehicles: float = 0.0               # on the lane
    queue: float = 0.0                  # of those, in the queue
    # Cars that passed the advance sensor in each of the last seconds, newest first. They may still
    # be driving. Without them, every car on the lane counts as waiting.
    recent_arrivals: tuple[float, ...] = ()
    green_s: float = 0.0                # how long the lane has been green; 0 if it is not
    left_since_green: float = 0.0       # cars that left in that time
    rate: float | None = None           # cars per second of green seen lately (tracking.py)

    def __post_init__(self):
        if not 0 <= self.queue <= self.vehicles + EPSILON:
            raise ValueError("a queue needs 0 <= queue <= vehicles")


Plan = Mapping[str, Sequence[tuple[str, float]]]    # intersection -> (signal state, seconds), in order


@dataclass
class LanePrediction:
    """One value per second; index 0 is now."""
    vehicles: list[float]
    waiting: list[float]                # in the queue, whether standing or creeping forward
    outside: list[float]                # arrived, but the road was full
    departures: list[float]             # in that second; 0 at index 0
    arrivals: list[float]
    blocked_s: float = 0.0              # green seconds lost because a road behind the junction was full


@dataclass
class Prediction:
    seconds: int
    lanes: dict[str, LanePrediction]
    in_transit: list[float] = field(default_factory=list)    # between two roads of the network

    @property
    def delay_s(self) -> float:
        """Car-seconds spent waiting, on the roads and outside."""
        return sum(sum(lane.waiting[1:]) + sum(lane.outside[1:]) for lane in self.lanes.values())


# ---------------------------------------------------------------- the model

def per_second(cumulative: Sequence[float], horizons_s: Sequence[int]) -> list[float]:
    """Expected arrivals per second, from expected arrivals until each horizon (a forecast)."""
    result, before, start = [], 0.0, 0
    for total, horizon in zip(cumulative, horizons_s, strict=True):
        if horizon <= start or total < before - EPSILON:
            raise ValueError("horizons must increase, and arrivals must not decrease")
        result += [(total - before) / (horizon - start)] * (horizon - start)
        before, start = total, horizon
    return result


def _signals(phases: Sequence[tuple[str, float]], seconds: int, name: str) -> list[str]:
    """The signal state in every second, the first one at index 0."""
    states: list[str] = []
    for state, duration in phases:
        if duration < 0 or abs(duration - round(duration)) > 1e-6:
            raise ValueError(f"{name}: phases must last whole seconds, 0 or more")
        states += [state] * round(duration)
        if len(states) >= seconds:
            return states[:seconds]
    raise ValueError(f"{name}: the plan covers {len(states)} of {seconds} s")


class _LaneRun:
    """One lane during one prediction."""

    def __init__(self, lane: Lane, start: LaneStart, parameters: Parameters, storage: float):
        self.lane, self.p = lane, parameters
        self.movements = [m for m in lane.movements if m.share > 0]
        self.storage = storage
        self.vehicles, self.left, self.outside = float(start.vehicles), 0.0, 0.0
        # entered[k]: cars that had entered by second k - offset, counting those on the lane at the
        # start, so that a car leaves the lane when ``left`` passes its number.
        history = [self.vehicles]
        for count in start.recent_arrivals:
            history.append(max(0.0, history[-1] - count))
        self.offset = len(history) - 1
        self.entered = history[::-1]
        self.joined = start.queue               # entered cars that have reached the queue
        self._join(0, start.queue)
        self.green_s, self.left_since_green = round(start.green_s), start.left_since_green
        self.rate = start.rate

    @property
    def waiting(self) -> float:
        return max(0.0, self.joined - self.left)

    def _join(self, second: int, queue: float) -> None:
        travel = max(0.0, self.lane.distance_m - queue * self.p.jam_spacing_m) / self.p.drive_speed_mps
        at = second - travel + self.offset
        k = int(max(0.0, at))
        arrived = self.entered[k]
        if at > k:
            arrived += (at - k) * (self.entered[k + 1] - arrived)
        self.joined = max(self.joined, min(arrived, self.entered[second + self.offset]))

    def arrive(self, second: int, count: float) -> float:
        """Returns how many get onto the road in this second; the others wait outside."""
        wanted = self.outside + count
        entering = min(wanted, max(0.0, self.storage - self.vehicles))
        self.outside = wanted - entering
        self.vehicles += entering
        self.entered.append(self.entered[-1] + entering)
        self._join(second, self.waiting)
        return entering

    def capacity(self, state: str) -> float:
        """How many cars could leave in this second if all roads behind the junction had room."""
        signals = [state[m.signal] for m in self.movements]
        if not any(s in "Gg" for s in signals):
            self.green_s, self.left_since_green = 0, 0.0
            return min(self.waiting, self.p.yellow_rate) if any(s in "yY" for s in signals) else 0.0
        self.green_s += 1
        if self.green_s <= self.p.start_delay_s:
            return 0.0
        # Cars reach the stop line in an unknown order. Until the first one that cannot simply go,
        # (1 - p) / p others get through on average, where p is the share of such cars.
        giving_way = sum(m.share for m, s in zip(self.movements, signals) if s == "g")
        stopped = sum(m.share for m, s in zip(self.movements, signals) if s not in "Gg")
        held_up = giving_way + stopped
        if held_up <= EPSILON:
            rate = self.rate or self.p.priority_rate
        else:
            free = self.p.head_start * (1 - held_up) / held_up - self.left_since_green
            slow = 0.0 if stopped > EPSILON else (self.rate or self.p.yielding_rate)
            rate = max(slow, min(self.p.priority_rate, max(0.0, free)))
        return min(self.waiting, rate)

    def leave(self, count: float) -> None:
        self.left += count
        self.left_since_green += count
        self.vehicles -= count


def discharge(lane: Lane, state: str, seconds: int, parameters: Parameters) -> list[float]:
    """Cars that leave an endless queue in each second of a green that starts now."""
    run = _LaneRun(lane, LaneStart(1e9, 1e9), parameters, 2e9)
    result = []
    for _ in range(seconds):
        result.append(run.capacity(state))
        run.leave(result[-1])
    return result


class QueueModel:
    def __init__(self, network: Network, parameters: Parameters | None = None):
        self.network = network
        self.parameters = parameters or load_parameters()

    def predict(self, start: Mapping[str, LaneStart], plan: Plan, arrivals: Mapping[str, Sequence[float]],
                seconds: int) -> Prediction:
        """``arrivals``: cars per second at each lane's advance sensor. A lane that is left out gets
        the cars that the model itself sends there; only lanes between junctions can be left out."""
        network, p = self.network, self.parameters
        if seconds < 1:
            raise ValueError("predict at least one second")
        if set(start) != set(network.lanes) or not set(arrivals) <= set(network.lanes):
            raise ValueError("start must name every lane, and arrivals only lanes of the network")
        if set(plan) != set(network.intersections):
            raise ValueError("the plan must name every intersection")
        states = {junction: _signals(phases, seconds, junction) for junction, phases in plan.items()}
        linked = set(network.lanes) - set(arrivals)
        for lane in sorted(linked):
            if not network.feeders(lane):
                raise ValueError(f"{lane}: an entry road needs arrivals")
        for lane, values in arrivals.items():
            if len(values) < seconds or any(value < 0 for value in values):
                raise ValueError(f"{lane}: arrivals must be 0 or more and cover {seconds} s")

        runs = {name: _LaneRun(lane, start[name], p, network.storage(name, p)) for name, lane in network.lanes.items()}
        result = {name: LanePrediction([run.vehicles], [run.waiting], [0.0], [0.0], [0.0]) for name, run in runs.items()}
        # Cars between two roads: they arrive ``crossing_s`` after they left, at least one second.
        hop = max(1, p.crossing_s)
        crossing = {name: [0.0] * (seconds + hop + 1) for name in linked}
        underway = dict.fromkeys(linked, 0.0)
        in_transit = [0.0]
        for t in range(1, seconds + 1):
            for name, run in runs.items():
                if name in linked:
                    count = crossing[name][t]
                    underway[name] -= count
                else:
                    count = arrivals[name][t - 1]
                run.arrive(t, count)
                result[name].arrivals.append(count)
            # Who wants to go where; a full road takes only what fits.
            wanted = {name: run.capacity(states[run.lane.intersection_id][t - 1]) for name, run in runs.items()}
            demand: dict[str, float] = {}
            for name, run in runs.items():
                for m in run.movements:
                    if m.exit_lane is not None and wanted[name] > 0:
                        demand[m.exit_lane] = demand.get(m.exit_lane, 0.0) + wanted[name] * m.share
            fits = {}
            for name, count in demand.items():
                room = max(0.0, runs[name].storage - runs[name].vehicles - runs[name].outside - underway.get(name, 0.0))
                fits[name] = 1.0 if count <= room else room / count
            for name, run in runs.items():
                # On a shared lane the car that cannot go on holds up those behind it.
                part = min((fits.get(m.exit_lane, 1.0) for m in run.movements), default=1.0)
                count = wanted[name] * part
                if wanted[name] > 0:
                    result[name].blocked_s += 1 - part
                run.leave(count)
                for m in run.movements:
                    if m.exit_lane in linked:
                        crossing[m.exit_lane][t + hop] += count * m.share
                        underway[m.exit_lane] += count * m.share
                values = result[name]
                values.departures.append(count)
                values.vehicles.append(run.vehicles)
                values.waiting.append(run.waiting)
                values.outside.append(run.outside)
            in_transit.append(sum(underway.values()))
        return Prediction(seconds, result, in_transit)


# ---------------------------------------------------------------- parameters

def load_parameters(path: Path = PARAMETERS_FILE) -> Parameters:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document["format"] != PARAMETERS_FORMAT:
        raise ValueError(f"{path}: made by another version")
    if not document["fitted_on_seeds"]:
        raise ValueError(f"{path}: does not say which seeds it was fitted on")
    return Parameters(**document["parameters"])
