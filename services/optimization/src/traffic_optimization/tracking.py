"""What the queueing model needs to know now, from sensors and signals only (decision 0019).

:class:`RoadTracker` is fed the same sensor reports that controllers get, one 5 s interval at a time.
It remembers who arrived lately and learns how fast each lane really empties on green. It never sees
true vehicle numbers or queues.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Mapping

from traffic_simulation.sensors import ADVANCE_OFFSET_M, LaneSensors, LaneSignal, QueueEstimate

from .queueing import PARAMETERS_FILE, LaneStart, Network, Parameters, load_parameters

HISTORY_S = 60                      # longer than any road needs to be driven
# A queue that reaches the advance sensor covers it for a while. Then there are also cars before the
# sensor, which it has not counted yet: as many as fit in those 15 m (measured, decision 0019).
FULL_OCCUPANCY_PERCENT = 50.0


@dataclass(frozen=True)
class RateSettings:
    """Where fitting starts; :func:`load_rate_settings` has the values chosen on training seeds."""
    trust_after_s: float = 40.0         # of green with a queue, until the sensor counts as much as the starting value
    fade_s: float = 600.0               # old observations lose their weight over this time
    settled_after_s: float = 5.0        # of green: before that, queues empty at another speed
    min_vehicles: int = 8               # fewer cars on the road may not be enough to keep the stop line busy


def load_rate_settings(path: Path = PARAMETERS_FILE) -> RateSettings:
    return RateSettings(**json.loads(path.read_text(encoding="utf-8"))["rates"])


class LaneTracker:
    def __init__(self, starting_rate: float, settings: RateSettings = RateSettings(), jam_spacing_m: float = 7.5):
        self.starting_rate, self.settings = starting_rate, settings
        self._uncounted = ADVANCE_OFFSET_M / jam_spacing_m
        self._covered: deque[float] = deque()       # occupancy of the advance sensor, last HISTORY_S
        self._cars = self._seconds = 0.0    # seen leaving a queue on green; both fade
        self._recent: list[float] = []      # arrivals per second, newest first
        self._vehicles = 0
        self._green_s = self._left_since_green = 0.0
        self.latest: LaneStart = LaneStart()

    @property
    def rate(self) -> float:
        """Cars per second of green."""
        trust = self.settings.trust_after_s
        return (self.starting_rate * trust + self._cars) / (trust + self._seconds)

    def add(self, interval_s: float, sensors: LaneSensors, signal: LaneSignal, queue: QueueEstimate) -> None:
        """The reports of the interval that just ended."""
        s, seconds = self.settings, round(interval_s)
        fade = math.exp(-interval_s / s.fade_s)
        self._cars, self._seconds = self._cars * fade, self._seconds * fade
        left, green_s = sensors.stop.vehicle_count, signal.time_in_signal_s if signal.signal == "green" else 0.0
        # Only intervals that were green from beginning to end, with enough cars at their beginning.
        if green_s >= interval_s + s.settled_after_s and self._vehicles >= s.min_vehicles:
            self._cars += left
            self._seconds += interval_s
        self._recent = ([sensors.advance.vehicle_count / interval_s] * seconds + self._recent)[:HISTORY_S]
        self._left_since_green = 0.0 if not green_s else left + (self._left_since_green if green_s > interval_s else 0.0)
        self._vehicles = queue.vehicles
        self._covered.append(sensors.advance.occupancy_percent)
        while len(self._covered) * interval_s > HISTORY_S:
            self._covered.popleft()
        uncounted = self._uncounted if max(self._covered, default=0.0) >= FULL_OCCUPANCY_PERCENT else 0.0
        vehicles = max(0.0, float(queue.vehicles)) + uncounted
        self.latest = LaneStart(vehicles, min(queue.queue + uncounted, vehicles), tuple(self._recent), green_s,
                                self._left_since_green, self.rate)


class RoadTracker:
    """All lanes of a network."""

    def __init__(self, network: Network, yielding: Mapping[str, bool], parameters: Parameters | None = None,
                 settings: RateSettings | None = None):
        """``yielding``: lanes on which some cars must give way on green, see :func:`yielding_lanes`."""
        p, settings = parameters or load_parameters(), settings or load_rate_settings()
        self.lanes = {lane: LaneTracker(p.yielding_rate if yielding[lane] else p.priority_rate, settings, p.jam_spacing_m)
                      for lane in network.lanes}

    def add(self, interval_s: float, sensors: Mapping[str, LaneSensors], signals: Mapping[str, LaneSignal],
            queues: Mapping[str, QueueEstimate]) -> None:
        for lane, tracker in self.lanes.items():
            tracker.add(interval_s, sensors[lane], signals[lane], queues[lane])

    def start(self) -> dict[str, LaneStart]:
        """The start of a prediction made now."""
        return {lane: tracker.latest for lane, tracker in self.lanes.items()}


def yielding_lanes(network: Network, signal_facts: Mapping[str, Mapping]) -> dict[str, bool]:
    """Lanes with a movement in use that only ever gets a green on which it must give way (``g``)."""
    result = {}
    for lane in network.lanes.values():
        states = [phase["state"] for phase in signal_facts[lane.intersection_id]["phases"]]
        result[lane.id] = any(m.share > 0 and not any(state[m.signal] == "G" for state in states) for m in lane.movements)
    return result
