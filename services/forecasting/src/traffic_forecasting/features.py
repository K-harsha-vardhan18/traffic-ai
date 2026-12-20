"""What an arrival forecast may know about every lane at one moment (decision 0016).

:class:`FeatureBuilder` is fed one sensor interval at a time and returns the features for the
moment that interval ended. It has never seen anything later, so the features cannot contain
the future. The same class is meant for building the dataset and for live forecasts.

Inputs are sensor reports, signal states and fixed road facts; nothing exact (decision 0014).
"""
from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from traffic_simulation.sensors import ADVANCE, STOP, LaneSensors, LaneSignal, QueueEstimator, place_detectors

INTERVAL_S = 5                      # one sensor report; also how often a forecast is made
BLOCK_S = 15                        # arrivals are counted and forecast in blocks of this length
LAGS = 8                            # past blocks given one by one
HISTORY_S = 300                     # the longest look back
WARM_UP_S = 60                      # no forecast before this much has been observed

_FEEDERS = ("queue", "vehicles", "departures_15s", "arrivals_30s", "arrivals_300s", "green", "time_in_signal_s")
FEATURES: tuple[str, ...] = (
    *(f"arrivals_15s_lag{n}" for n in range(1, LAGS + 1)),          # lag1 is the latest block
    "arrivals_60s", "arrivals_180s", "arrivals_300s",
    "advance_occupancy_percent", "advance_speed_mps",
    "departures_15s", "departures_60s", "stop_occupancy_percent",
    "vehicles", "queue", "queue_growth_30s", "queue_growth_60s",    # estimates
    "green", "time_in_signal_s",
    "is_entry", "length_m", "left_only",                            # left_only: a left-turn lane (decision 0024)
    # The lanes that feed this one; missing for network entries.
    *(f"straight_{name}" for name in _FEEDERS),
    *(f"turning_{name}" for name in _FEEDERS),
    "entered_60s", "entered_300s",                                  # whole network, per entry road
)


class _History:
    """Values of the last HISTORY_S seconds, one row per interval; counts are kept as running totals."""

    def __init__(self, lanes: int):
        self.size = HISTORY_S // INTERVAL_S + 1
        self.rows = np.zeros((self.size, lanes))
        self.count = 0              # rows ever added, not counting the zero row for time 0

    def add(self, row: np.ndarray) -> None:
        self.count += 1
        self.rows[self.count % self.size] = row

    def ago(self, seconds: int) -> np.ndarray:
        """The row from ``seconds`` before the latest one."""
        back = seconds // INTERVAL_S
        if back > self.count or back >= self.size:
            raise IndexError(f"no data from {seconds} s ago")
        return self.rows[(self.count - back) % self.size]


class FeatureBuilder:
    """Features of every lane of one network, in the order of ``self.lanes``."""

    def __init__(self, lane_facts: Mapping[str, Mapping[str, Any]]):
        """``lane_facts``: ``lanes`` of a run's metadata.json (intersection, length, feeding lanes)."""
        self.lanes: tuple[str, ...] = tuple(sorted(lane_facts))
        index = {lane: i for i, lane in enumerate(self.lanes)}
        self._lengths = np.array([float(lane_facts[lane]["length_m"]) for lane in self.lanes])
        self._feeders = {
            "straight": [[index[f["lane_id"]] for f in lane_facts[lane]["fed_by"] if f["movement"] == "straight"]
                         for lane in self.lanes],
            "turning": [[index[f["lane_id"]] for f in lane_facts[lane]["fed_by"] if f["movement"] != "straight"]
                        for lane in self.lanes],
        }
        self._entry = np.array([not lane_facts[lane]["fed_by"] for lane in self.lanes])
        self._entry_roads = max(1, len({lane.rsplit("_", 1)[0] for lane, entry in zip(self.lanes, self._entry) if entry}))
        self._left_only = np.array([list(lane_facts[lane].get("movements", ())) == ["left"] for lane in self.lanes])
        position = {d.detector_id: d.position_m for d in place_detectors(
            {lane: facts["intersection_id"] for lane, facts in lane_facts.items()},
            {lane: facts["length_m"] for lane, facts in lane_facts.items()})}
        self._estimators = [QueueEstimator(position[f"{lane}:{STOP}"] - position[f"{lane}:{ADVANCE}"]) for lane in self.lanes]
        n = len(self.lanes)
        self._arrived, self._left, self._queues = _History(n), _History(n), _History(n)
        self._vehicles = np.zeros(n)
        self._latest: dict[str, np.ndarray] = {}
        self.time_s = 0.0

    def add(self, time_s: float, sensors: Mapping[str, LaneSensors], signals: Mapping[str, LaneSignal]) -> None:
        """The reports of the interval that ended at ``time_s``, for every lane and without gaps."""
        if time_s != self.time_s + INTERVAL_S:
            raise ValueError(f"expected the interval ending at {self.time_s + INTERVAL_S:g} s, not {time_s:g} s")
        if set(sensors) != set(self.lanes) or set(signals) != set(self.lanes):
            raise ValueError(f"{time_s:g} s: sensor reports and signals are needed for exactly the network's lanes")
        self.time_s = time_s
        reports, lights = [sensors[lane] for lane in self.lanes], [signals[lane] for lane in self.lanes]
        self._arrived.add(self._arrived.ago(0) + [r.advance.vehicle_count for r in reports])
        self._left.add(self._left.ago(0) + [r.stop.vehicle_count for r in reports])
        estimates = [estimator.update(time_s, INTERVAL_S, r, light.signal == "green")
                     for estimator, r, light in zip(self._estimators, reports, lights)]
        self._queues.add(np.array([e.queue for e in estimates]))
        self._vehicles = np.array([e.vehicles for e in estimates], dtype=float)
        self._latest = {
            "advance_occupancy_percent": np.array([r.advance.occupancy_percent for r in reports]),
            "advance_speed_mps": np.array([np.nan if r.advance.mean_speed_mps is None else r.advance.mean_speed_mps
                                           for r in reports]),
            "stop_occupancy_percent": np.array([r.stop.occupancy_percent for r in reports]),
            "green": np.array([float(light.signal == "green") for light in lights]),
            "time_in_signal_s": np.array([light.time_in_signal_s for light in lights], dtype=float),
        }

    @property
    def ready(self) -> bool:
        return self.time_s >= WARM_UP_S

    def _total(self, history: _History, seconds: int) -> np.ndarray:
        """Vehicles in the last ``seconds``; scaled up while the run is younger than that."""
        available = min(seconds, round(self.time_s))
        return (history.ago(0) - history.ago(available)) * (seconds / available)

    def features(self) -> np.ndarray:
        """One row per lane, one column per name in FEATURES; unknown values are NaN."""
        if not self.ready:
            raise RuntimeError(f"features need {WARM_UP_S} s of data")
        n, missing = len(self.lanes), np.full(len(self.lanes), np.nan)
        values: dict[str, np.ndarray] = {}
        for lag in range(1, LAGS + 1):
            known = lag * BLOCK_S <= self.time_s
            values[f"arrivals_15s_lag{lag}"] = (self._arrived.ago((lag - 1) * BLOCK_S) - self._arrived.ago(lag * BLOCK_S)
                                                if known else missing)
        for seconds in (30, 60, 180, 300):
            values[f"arrivals_{seconds}s"] = self._total(self._arrived, seconds)
        for seconds in (15, 60):
            values[f"departures_{seconds}s"] = self._total(self._left, seconds)
        values["vehicles"], values["queue"] = self._vehicles, self._queues.ago(0)
        for seconds in (30, 60):
            values[f"queue_growth_{seconds}s"] = self._queues.ago(0) - self._queues.ago(seconds)
        values.update(self._latest)
        values["is_entry"], values["length_m"], values["left_only"] = self._entry.astype(float), self._lengths, self._left_only.astype(float)
        for kind, feeders in self._feeders.items():
            for name in _FEEDERS:
                # Several feeding lanes: counts add up; any green counts, with its shortest time.
                combine = {"green": np.max, "time_in_signal_s": np.min}.get(name, np.sum)
                values[f"{kind}_{name}"] = np.array([combine(values[name][lanes]) if lanes else np.nan for lanes in feeders])
        for seconds in (60, 300):
            # Per entry road, so that it means the same on networks of any size (decision 0024).
            values[f"entered_{seconds}s"] = np.full(n, values[f"arrivals_{seconds}s"][self._entry].sum() / self._entry_roads)
        return np.column_stack([values[name] for name in FEATURES])
