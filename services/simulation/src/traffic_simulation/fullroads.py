"""Roads between junctions that are full (decision 0022).

A lane is full when its free space (length - queue extent) is below one jam spacing: no car can enter it,
as for spillback (decision 0013). Fed one step at a time (``after_step`` as a Runner hook), it counts

- **green into a full road**: seconds in which a lane has green and a waiting car for a movement whose
  lane behind the junction is full, in lane-seconds (a lane counts once, however many of its movements
  lead into full lanes);
- **cars when full**: the number of cars on a lane at each moment it becomes full, for fitting the
  queueing model (``traffic_optimization.check``).

It reads SUMO's exact data, so it is for evaluation only; no controller sees it.
"""
from __future__ import annotations

from typing import Any, Mapping

FORMAT = "traffic-ai/full-roads@1"      # run artifact full_roads.json (not a shared contract)


class FullRoads:
    def __init__(self, signal_facts: Mapping[str, Mapping[str, Any]], lanes: Mapping[str, Any], jam_spacing_m: float,
                 step_length_s: float = 1.0):
        if not jam_spacing_m > 0 or not step_length_s > 0:
            raise ValueError("jam spacing and step length must be positive")
        self.jam_spacing_m, self.step_length_s = jam_spacing_m, step_length_s
        # junction -> (signal index, lane, the lane behind the junction) of every movement into the network
        self._movements = {junction: [(k, m["lane_id"], m["exit_lane_id"]) for k, m in enumerate(facts["movements"])
                                      if m["share"] > 0 and m["exit_lane_id"] in lanes]
                           for junction, facts in sorted(signal_facts.items())}
        self.between = sorted({exit_lane for own in self._movements.values() for _, _, exit_lane in own})
        self.green_into_full_s = 0.0
        self.green_into_s = dict.fromkeys(self.between, 0.0)     # the same per full lane; a lane may count for two
        self.full_s = dict.fromkeys(self.between, 0.0)
        self.cars_when_full: dict[str, list[int]] = {lane: [] for lane in sorted(lanes)}
        self._full: set[str] = set()

    @classmethod
    def from_backend(cls, backend, step_length_s: float) -> "FullRoads":
        """For a started TraCIBackend."""
        return cls(backend.signal_facts, backend.lanes, backend.jam_spacing_m, step_length_s)

    def after_step(self, runner, data, signals, rows) -> None:
        self.add_step(data["lanes"], {junction: signal.state for junction, signal in signals.items()})

    def add_step(self, lanes: Mapping[str, Mapping[str, Any]], states: Mapping[str, str]) -> None:
        """``lanes``: per lane its ``length_m``, ``queue_extent_m``, ``vehicle_count`` and ``queue_length_vehicles``."""
        full = {lane for lane in self.cars_when_full if lanes[lane]["length_m"] - lanes[lane]["queue_extent_m"] < self.jam_spacing_m}
        for lane in sorted(full - self._full):
            self.cars_when_full[lane].append(int(lanes[lane]["vehicle_count"]))
        self._full = full
        for lane in full.intersection(self.between):
            self.full_s[lane] += self.step_length_s
        wasted = {(lane, exit_lane) for junction, own in self._movements.items() for k, lane, exit_lane in own
                  if exit_lane in full and states[junction][k] in "Gg" and lanes[lane]["queue_length_vehicles"] > 0}
        self.green_into_full_s += len({lane for lane, _ in wasted}) * self.step_length_s
        for _, exit_lane in wasted:
            self.green_into_s[exit_lane] += self.step_length_s

    def document(self) -> dict[str, Any]:
        return {"format": FORMAT, "jam_spacing_m": self.jam_spacing_m, "between_junctions": self.between,
                "green_into_full_road_s": self.green_into_full_s,
                "green_into_s": self.green_into_s, "full_s": self.full_s, "cars_when_full": self.cars_when_full}
