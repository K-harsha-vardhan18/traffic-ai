"""Traffic KPIs per lane, approach, intersection and network, over time windows (decision 0009).

Fed one simulation step at a time (``add_step``, or ``after_step`` as a Runner hook) with
the vehicle ids on every incoming lane and the ids of halted vehicles (speed < 0.1 m/s,
SUMO's halting threshold). Definitions, for a window of covered duration T seconds:

- arrivals: vehicles that appear on a lane (or approach) that were not on it the step
  before; arrival rate = arrivals / T * 3600 veh/h.
- departures: vehicles that were on it the step before and are gone now (teleported
  vehicles are counted separately, not as departures); departure rate likewise in veh/h.
- throughput (intersection): departures from all of its approaches, veh/h.
- queue: halted vehicles (TrafficObservation.queue_length_vehicles); the window reports
  the time mean and the maximum of the per-step value (summed over lanes for approaches
  and intersections).
- delay: seconds a vehicle spends halted on an approach *or inside the junction after
  crossing that approach's stop line* (a car blocked in the junction box is delayed by the
  intersection). It is counted once the vehicle has cleared the junction and attributed to
  the window that happens in; mean delay = mean over those vehicles. Vehicles not yet
  through when the run ends are reported, not averaged.
- halted vehicle-seconds: per lane, vehicles whose front is on the lane; per approach, that
  plus vehicles halted inside the junction whose back is still on the approach. The approach
  value equals SUMO's laneData waitingTime, which counts a vehicle while any part of it is
  on the lane. (Delay keeps counting after the back has left, until the junction is cleared.)

A step ending at time t covers (t - step, t] and belongs to the window containing
t - step, which is how SUMO's own laneData output assigns it. A vehicle inserted during a
step was not on the lane for that step, so it gains no halted time or delay in it (SUMO
does the same); it does count as an arrival.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import math
from typing import Any, Iterable, Mapping


def approach_of(lane_id: str) -> str:
    """Lane ``W_J1_0`` belongs to approach (edge) ``W_J1``."""
    return lane_id.rsplit("_", 1)[0]


SCHEMA_VERSION = "1.0.0"   # TrafficKpis contract (decision 0010)


def check_kpis(document: Mapping[str, Any]) -> None:
    """TrafficKpis domain rules JSON Schema cannot express; raises ValueError."""
    previous_end = None
    for window in document["windows"]:
        label = f"window {window['index']}"
        if abs(window["end_s"] - window["start_s"] - window["duration_s"]) > 1e-6:
            raise ValueError(f"{label}: end_s - start_s != duration_s")
        if window["duration_s"] > document["window_s"] + 1e-6:
            raise ValueError(f"{label}: longer than window_s")
        if previous_end is not None and abs(window["start_s"] - previous_end) > 1e-6:
            raise ValueError(f"{label}: windows are not contiguous")
        previous_end = window["end_s"]
        intersections = {i["intersection_id"] for i in window["intersections"]}
        for kind, key in (("lanes", "lane_id"), ("approaches", "approach_id"), ("intersections", "intersection_id")):
            ids = [entry[key] for entry in window[kind]]
            if len(set(ids)) != len(ids):
                raise ValueError(f"{label}: duplicate {key}")
            for entry in window[kind]:
                if entry["max_queue_vehicles"] + 1e-9 < entry["mean_queue_vehicles"]:
                    raise ValueError(f"{label}: {entry[key]} max queue below mean queue")
                if entry["intersection_id"] not in intersections:
                    raise ValueError(f"{label}: {entry[key]} intersection {entry['intersection_id']} not listed")
    if previous_end is not None and previous_end > document["simulation_time_s"] + 1e-6:
        raise ValueError("windows end after simulation_time_s")


def kpi_validator():
    """Validates a TrafficKpis document against the shared schema; raises on failure."""
    from .observations import repository_root, validator
    return validator(repository_root() / "packages/contracts/schemas/TrafficKpis.schema.json")


def _rate(count: int, duration_s: float) -> float:
    return count / duration_s * 3600 if duration_s > 0 else 0.0


@dataclass
class _Counts:
    arrivals: int = 0
    departures: int = 0
    teleported: int = 0
    halted_s: float = 0.0
    queue_sum: float = 0.0
    queue_max: int = 0
    delays: list[float] = field(default_factory=list)

    def queue(self, value: int) -> None:
        self.queue_sum += value
        self.queue_max = max(self.queue_max, value)


@dataclass
class _Window:
    index: int
    steps: int = 0
    lanes: dict[str, _Counts] = field(default_factory=lambda: defaultdict(_Counts))
    approaches: dict[str, _Counts] = field(default_factory=lambda: defaultdict(_Counts))
    intersections: dict[str, _Counts] = field(default_factory=lambda: defaultdict(_Counts))


class KpiCollector:
    def __init__(self, lanes: Mapping[str, str], step_length_s: float, window_s: float = 300):
        """``lanes`` maps each incoming lane id to its intersection id."""
        if step_length_s <= 0 or window_s <= 0:
            raise ValueError("step length and window must be positive")
        if abs(window_s / step_length_s - round(window_s / step_length_s)) > 1e-9:
            raise ValueError("window must be a whole number of steps")
        self.lanes = dict(sorted(lanes.items()))
        self.approaches = {approach_of(lane): j for lane, j in self.lanes.items()}
        self.step_length_s = float(step_length_s)
        self.window_s = float(window_s)
        self._on_lane: dict[str, set[str]] = {lane: set() for lane in self.lanes}
        self._on_approach: dict[str, set[str]] = {a: set() for a in self.approaches}
        self._through: dict[str, set[str]] = {a: set() for a in self.approaches}   # approach + junction
        self._delay: dict[str, dict[str, float]] = {a: {} for a in self.approaches}
        self._windows: dict[int, _Window] = {}
        self.time_s = 0.0
        # Finished delay per vehicle, summed over every intersection it went through.
        self.vehicle_delay_s: dict[str, float] = defaultdict(float)

    # ------------------------------------------------------------ input

    def after_step(self, runner, data, signal_states=None, rows=None) -> None:
        """Runner.after_step hook."""
        self.add_step(data["time"], data["lanes"], data["halted_vehicle_ids"], data.get("teleport_started_ids", ()),
                      data.get("junction_vehicles", {}), data.get("departed", ()))

    def add_step(self, time_s: float, lanes: Mapping[str, Mapping[str, Any]], halted_ids: Iterable[str],
                 teleported_ids: Iterable[str] = (),
                 junction_vehicles: Mapping[str, Mapping[str, Any]] | None = None,
                 inserted_ids: Iterable[str] = ()) -> None:
        """``junction_vehicles``: vehicle -> {"approach": edge id, "back_on_approach": bool} for
        vehicles inside a signalized junction (TraCIBackend reports this)."""
        dt = self.step_length_s
        self.time_s = float(time_s)
        index = int(math.floor((time_s - dt) / self.window_s + 1e-9))
        window = self._windows.setdefault(index, _Window(index))
        window.steps += 1
        # Halted time accrues only for vehicles that were present during the step.
        halted = set(halted_ids) - set(inserted_ids)
        teleported = set(teleported_ids)
        on_approach: dict[str, set[str]] = defaultdict(set)
        approach_queue: dict[str, int] = defaultdict(int)

        for lane, intersection in self.lanes.items():
            values = lanes[lane]
            now, before = set(values["vehicle_ids"]), self._on_lane[lane]
            counts = window.lanes[lane]
            gone = before - now
            counts.arrivals += len(now - before)
            counts.teleported += len(gone & teleported)
            counts.departures += len(gone - teleported)
            counts.halted_s += dt * len(now & halted)
            counts.queue(values["queue_length_vehicles"])
            self._on_lane[lane] = now
            on_approach[approach_of(lane)] |= now
            approach_queue[approach_of(lane)] += values["queue_length_vehicles"]

        crossing: dict[str, set[str]] = defaultdict(set)
        overhanging: dict[str, set[str]] = defaultdict(set)
        for vehicle, where in (junction_vehicles or {}).items():
            crossing[where["approach"]].add(vehicle)
            if where["back_on_approach"]:
                overhanging[where["approach"]].add(vehicle)
        intersection_queue: dict[str, int] = defaultdict(int)
        for approach, intersection in self.approaches.items():
            now, before = on_approach[approach], self._on_approach[approach]
            counts, node = window.approaches[approach], window.intersections[intersection]
            # Arrivals and departures at the stop line (front of the vehicle), as SUMO counts them.
            arrived, gone = len(now - before), before - now
            left = len(gone - teleported)
            counts.arrivals += arrived
            node.arrivals += arrived
            counts.departures += left
            node.departures += left
            counts.teleported += len(gone & teleported)
            node.teleported += len(gone & teleported)
            # Delay runs until the vehicle has cleared the junction.
            through, through_before = now | crossing[approach], self._through[approach]
            counts.halted_s += dt * len((now | overhanging[approach]) & halted)
            delays = self._delay[approach]
            for vehicle in through:
                delays[vehicle] = delays.get(vehicle, 0.0) + (dt if vehicle in halted else 0.0)
            for vehicle in through_before - through:
                delay = delays.pop(vehicle, 0.0)
                if vehicle not in teleported:
                    counts.delays.append(delay)
                    node.delays.append(delay)
                    self.vehicle_delay_s[vehicle] += delay
            counts.queue(approach_queue[approach])
            intersection_queue[intersection] += approach_queue[approach]
            self._on_approach[approach] = now
            self._through[approach] = through
        for intersection in set(self.approaches.values()):
            window.intersections[intersection].queue(intersection_queue[intersection])

    # ------------------------------------------------------------ output

    def document(self, run_id: str) -> dict[str, Any]:
        """The report as a checked TrafficKpis 1.0.0 document (decision 0010)."""
        document = {"schema_version": SCHEMA_VERSION, "run_id": str(run_id), "simulation_time_s": self.time_s,
                    **self.report()}
        check_kpis(document)
        return document

    def report(self) -> dict[str, Any]:
        """All windows so far; the last one is marked partial if it is not complete."""
        full_steps = round(self.window_s / self.step_length_s)
        windows = []
        for index in sorted(self._windows):
            window = self._windows[index]
            duration = window.steps * self.step_length_s

            def mean_queue(c: _Counts) -> float:
                return c.queue_sum / window.steps if window.steps else 0.0

            def mean_delay(c: _Counts) -> float | None:
                return sum(c.delays) / len(c.delays) if c.delays else None

            all_delays = [d for c in window.approaches.values() for d in c.delays]
            departures = sum(c.departures for c in window.approaches.values())
            windows.append({
                "index": index,
                "start_s": index * self.window_s,
                "end_s": index * self.window_s + duration,
                "duration_s": duration,
                "partial": window.steps < full_steps,
                "lanes": [{
                    "lane_id": lane, "intersection_id": self.lanes[lane],
                    "arrivals": c.arrivals, "departures": c.departures, "teleported": c.teleported,
                    "arrival_rate_vph": _rate(c.arrivals, duration), "departure_rate_vph": _rate(c.departures, duration),
                    "halted_vehicle_s": c.halted_s, "mean_queue_vehicles": mean_queue(c), "max_queue_vehicles": c.queue_max,
                } for lane, c in ((lane, window.lanes[lane]) for lane in self.lanes)],
                "approaches": [{
                    "approach_id": a, "intersection_id": self.approaches[a],
                    "arrivals": c.arrivals, "departures": c.departures, "teleported": c.teleported,
                    "arrival_rate_vph": _rate(c.arrivals, duration), "departure_rate_vph": _rate(c.departures, duration),
                    "halted_vehicle_s": c.halted_s, "mean_delay_s": mean_delay(c), "delayed_vehicles": len(c.delays),
                    "mean_queue_vehicles": mean_queue(c), "max_queue_vehicles": c.queue_max,
                } for a, c in ((a, window.approaches[a]) for a in self.approaches)],
                "intersections": [{
                    "intersection_id": j, "arrivals": c.arrivals, "departures": c.departures,
                    "arrival_rate_vph": _rate(c.arrivals, duration), "throughput_vph": _rate(c.departures, duration),
                    "mean_delay_s": mean_delay(c), "mean_queue_vehicles": mean_queue(c), "max_queue_vehicles": c.queue_max,
                } for j, c in ((j, window.intersections[j]) for j in sorted(set(self.approaches.values()),
                                                                           key=lambda s: (len(s), s)))],
                # Summed over intersections: a vehicle crossing three intersections counts three times.
                "network": {
                    "approach_arrivals": sum(c.arrivals for c in window.approaches.values()),
                    "approach_departures": departures,
                    "throughput_vph": _rate(departures, duration),
                    "mean_delay_s": sum(all_delays) / len(all_delays) if all_delays else None,
                    "mean_queue_vehicles": sum(mean_queue(window.lanes[lane]) for lane in self.lanes),
                },
            })
        return {
            "window_s": self.window_s,
            "step_length_s": self.step_length_s,
            "windows": windows,
            # Vehicles still on an approach or in a junction: their delay is not finished.
            "still_on_approach": sum(len(d) for d in self._delay.values()),
        }
