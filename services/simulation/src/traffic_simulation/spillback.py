"""Spillback: road storage, queue extent and spillback events per incoming lane (decision 0013).

Fed one step at a time (``add_step``, or ``after_step`` as a Runner hook) with each incoming
lane's ``queue_extent_m``: the distance from the stop line to the back of the farthest-upstream
halted vehicle on the lane (TraCIBackend measures it). For a lane of length L:

- occupancy = queue extent / L; free space = L - queue extent;
- storage = L / jam spacing (length + minGap of the vehicle type), in vehicles;
- **blocked**: free space below one jam spacing, so no vehicle can enter the lane and its
  upstream node (a signal, or a network entry) is blocked.

A spillback event starts at the first step with occupancy >= ``start_occupancy`` and ends at
the first step with occupancy < ``end_occupancy`` (hysteresis). It is recorded if it lasted at
least ``min_duration_s``; one still open when the run ends is recorded as ongoing. A step
ending at t is sampled at t.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

from .kpis import approach_of

FORMAT = "traffic-ai/spillback@1"   # run artifact spillback.json (not a shared contract)
_EPS = 1e-9


@dataclass(frozen=True)
class SpillbackParameters:
    start_occupancy: float = 0.90
    end_occupancy: float = 0.80
    min_duration_s: float = 5.0

    def __post_init__(self):
        if not 0 < self.end_occupancy <= self.start_occupancy <= 1:
            raise ValueError("need 0 < end_occupancy <= start_occupancy <= 1")
        if self.min_duration_s < 0:
            raise ValueError("min_duration_s must not be negative")


@dataclass
class _Event:
    start_s: float
    peak_occupancy: float = 0.0
    peak_queue_extent_m: float = 0.0
    blocked_s: float = 0.0


@dataclass
class _Lane:
    lane_id: str
    road_id: str
    upstream_node: str
    upstream_kind: str          # "signal" or "entry"
    intersection_id: str        # the downstream signal
    length_m: float
    storage_vehicles: float
    peak_occupancy: float = 0.0
    peak_queue_extent_m: float = 0.0
    time_at_or_above_start_s: float = 0.0
    blocked_s: float = 0.0
    open: _Event | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


class SpillbackDetector:
    def __init__(self, lanes: Mapping[str, str], upstream: Mapping[str, str], lengths: Mapping[str, float],
                 jam_spacing_m: float, step_length_s: float, parameters: SpillbackParameters = SpillbackParameters()):
        """``lanes`` maps incoming lane -> downstream signal, ``upstream`` lane -> the node its road
        starts at, ``lengths`` lane -> length in metres."""
        if step_length_s <= 0 or jam_spacing_m <= 0:
            raise ValueError("step length and jam spacing must be positive")
        signals = set(lanes.values())
        self.parameters = parameters
        self.step_length_s = float(step_length_s)
        self.jam_spacing_m = float(jam_spacing_m)
        self.time_s = 0.0
        self._lanes: dict[str, _Lane] = {}
        for lane, intersection in sorted(lanes.items()):
            length = float(lengths[lane])
            if length <= 0:
                raise ValueError(f"{lane}: lane length must be positive")
            node = upstream[lane]
            self._lanes[lane] = _Lane(lane, approach_of(lane), node, "signal" if node in signals else "entry",
                                      intersection, length, length / self.jam_spacing_m)

    @classmethod
    def from_backend(cls, backend, step_length_s: float, parameters: SpillbackParameters = SpillbackParameters()):
        """For a started TraCIBackend."""
        return cls(backend.lanes, backend.lane_upstream, backend.lane_lengths, backend.jam_spacing_m,
                   step_length_s, parameters)

    # ------------------------------------------------------------ input

    def after_step(self, runner, data, signal_states=None, rows=None) -> None:
        """Runner.after_step hook."""
        self.add_step(data["time"], {lane: values["queue_extent_m"] for lane, values in data["lanes"].items()})

    def add_step(self, time_s: float, queue_extent_m: Mapping[str, float]) -> None:
        dt, p = self.step_length_s, self.parameters
        self.time_s = float(time_s)
        for lane in self._lanes.values():
            extent = float(queue_extent_m[lane.lane_id])
            if not -_EPS <= extent <= lane.length_m + _EPS:
                raise ValueError(f"{lane.lane_id}: queue extent {extent} m outside 0..{lane.length_m} m")
            occupancy = min(1.0, max(0.0, extent / lane.length_m))
            blocked = lane.length_m - extent < self.jam_spacing_m - _EPS
            lane.peak_occupancy = max(lane.peak_occupancy, occupancy)
            lane.peak_queue_extent_m = max(lane.peak_queue_extent_m, extent)
            if occupancy >= p.start_occupancy - _EPS:
                lane.time_at_or_above_start_s += dt
            if blocked:
                lane.blocked_s += dt
            event = lane.open
            if event is None and occupancy >= p.start_occupancy - _EPS:
                event = lane.open = _Event(self.time_s)
            if event is None:
                continue
            if occupancy < p.end_occupancy - _EPS:
                self._close(lane, end_s=self.time_s)
                continue
            event.peak_occupancy = max(event.peak_occupancy, occupancy)
            event.peak_queue_extent_m = max(event.peak_queue_extent_m, extent)
            if blocked:
                event.blocked_s += dt

    def _close(self, lane: _Lane, end_s: float) -> None:
        record = self._record(lane, lane.open, end_s)
        lane.open = None
        if record is not None:
            lane.events.append(record)

    def _record(self, lane: _Lane, event: _Event, end_s: float | None) -> dict[str, Any] | None:
        """The event as recorded (end_s None: still open), or None if it is too short to count."""
        duration = (end_s if end_s is not None else self.time_s + self.step_length_s) - event.start_s
        if duration < self.parameters.min_duration_s - _EPS:
            return None
        return {
            "lane_id": lane.lane_id, "road_id": lane.road_id, "upstream_node": lane.upstream_node,
            "upstream_kind": lane.upstream_kind, "intersection_id": lane.intersection_id,
            "start_s": event.start_s, "end_s": end_s, "duration_s": duration, "ongoing": end_s is None,
            "peak_occupancy": event.peak_occupancy, "peak_queue_extent_m": event.peak_queue_extent_m,
            "blocked_s": event.blocked_s,
        }

    # ------------------------------------------------------------ output

    def events(self) -> list[dict[str, Any]]:
        """Recorded events, plus open ones long enough to count (marked ongoing), by start time."""
        found = [event for lane in self._lanes.values() for event in lane.events]
        found += [record for lane in self._lanes.values() if lane.open is not None
                  for record in [self._record(lane, lane.open, None)] if record is not None]
        return sorted(found, key=lambda e: (e["start_s"], e["lane_id"]))

    def document(self, run_id: str) -> dict[str, Any]:
        events = self.events()
        return {
            "format": FORMAT, "run_id": str(run_id), "simulation_time_s": self.time_s,
            "step_length_s": self.step_length_s, "jam_spacing_m": self.jam_spacing_m,
            "parameters": asdict(self.parameters),
            "lanes": [{
                "lane_id": lane.lane_id, "road_id": lane.road_id, "upstream_node": lane.upstream_node,
                "upstream_kind": lane.upstream_kind, "intersection_id": lane.intersection_id,
                "length_m": lane.length_m, "storage_vehicles": lane.storage_vehicles,
                "peak_occupancy": lane.peak_occupancy, "peak_queue_extent_m": lane.peak_queue_extent_m,
                "time_at_or_above_start_s": lane.time_at_or_above_start_s, "blocked_s": lane.blocked_s,
                "events": sum(1 for e in events if e["lane_id"] == lane.lane_id),
            } for lane in self._lanes.values()],
            "events": events,
            "totals": {
                "events": len(events),
                # Only these block another intersection; entry events block insertion.
                "signal_events": sum(1 for e in events if e["upstream_kind"] == "signal"),
                "entry_events": sum(1 for e in events if e["upstream_kind"] == "entry"),
                "roads_with_events": sorted({e["road_id"] for e in events}),
            },
        }


def check_document(document: Mapping[str, Any]) -> None:
    """Domain rules of spillback.json; raises ValueError."""
    p = document["parameters"]
    lanes = {lane["lane_id"]: lane for lane in document["lanes"]}
    for event in document["events"]:
        lane = lanes[event["lane_id"]]
        label = f"{event['lane_id']} at {event['start_s']}"
        if event["road_id"] != lane["road_id"] or event["intersection_id"] != lane["intersection_id"]:
            raise ValueError(f"{label}: road or intersection differs from its lane")
        if event["duration_s"] + _EPS < p["min_duration_s"]:
            raise ValueError(f"{label}: shorter than min_duration_s")
        if event["ongoing"] != (event["end_s"] is None):
            raise ValueError(f"{label}: ongoing must mean end_s is null")
        if not event["ongoing"] and abs(event["end_s"] - event["start_s"] - event["duration_s"]) > 1e-6:
            raise ValueError(f"{label}: end_s - start_s != duration_s")
        if event["peak_occupancy"] + _EPS < p["start_occupancy"] or event["peak_occupancy"] > 1 + _EPS:
            raise ValueError(f"{label}: peak occupancy outside start_occupancy..1")
        if event["blocked_s"] > event["duration_s"] + _EPS:
            raise ValueError(f"{label}: blocked longer than the event")
    for lane_id in lanes:
        spans = sorted((e["start_s"], e["end_s"] if e["end_s"] is not None else float("inf"))
                       for e in document["events"] if e["lane_id"] == lane_id)
        if any(a_end > b_start + _EPS for (_, a_end), (b_start, _) in zip(spans, spans[1:])):
            raise ValueError(f"{lane_id}: events overlap")
