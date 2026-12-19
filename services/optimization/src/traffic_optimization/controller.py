"""The predictive controller (decision 0021): sensors, forecast and planner, every 5 s.

It knows what every controller knows: sensor reports, queue estimates, signals and fixed road facts
(decision 0014). ``traffic_simulation`` finds it through the entry point in pyproject.toml.
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from traffic_forecasting.features import INTERVAL_S, FeatureBuilder
from traffic_forecasting.live import knows_network
from traffic_forecasting.model import HORIZONS_S, load as load_arrival_model
from traffic_simulation.baselines import Junction
from traffic_simulation.controllers import Controller, ControllerConfig, GreenDurationCommand, NetworkInfo, Snapshot

from .planner import Limits, Planner, PlanModel, Signal, Situation
from .queueing import Network, per_second
from .tracking import RoadTracker, yielding_lanes

SETTINGS_FILE = Path(__file__).parent / "predictive.json"
SETTINGS_FORMAT = "traffic-ai/predictive@1"
NUMBERS = ("long_wait_weight", "horizon_s", "shortest_green_s", "longest_red_s")
# ``range`` plans for few, the expected and many arrivals at once (change 5); ``last_minute`` uses no model.
FORECASTS = ("expected", "range", "last_minute")
LAST_MINUTE_S = 60
WAITING_FROM = 0.5                  # estimated cars in the queue; less than one car is not a waiting car


@lru_cache(maxsize=1)
def _tuned() -> dict[str, Any]:
    document = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    if document["format"] != SETTINGS_FORMAT:
        raise ValueError(f"{SETTINGS_FILE}: made by another version")
    return document["settings"]


class PredictiveController(Controller):
    """Every 5 s, tries many signal plans in a traffic model and uses the one with the least waiting."""

    # ``long_wait_weight``: waiting on a lane counts 1 + this x minutes that its first car has been there.
    # ``horizon_s``: how far it looks ahead. ``longest_red_s``: for a lane with a waiting car (change 6).
    name = "predictive"
    may_run_test_seeds = False

    @classmethod
    def settings_of(cls, config: ControllerConfig) -> dict[str, float | str]:
        settings = dict(_tuned() if config.settings is None else config.settings)
        if set(settings) != {*NUMBERS, "forecast"}:
            raise ValueError(f"controller {cls.name}: settings must be {sorted((*NUMBERS, 'forecast'))}, not {sorted(settings)}")
        if settings["forecast"] not in FORECASTS:
            raise ValueError(f"controller {cls.name}: forecast must be one of {FORECASTS}")
        for name in NUMBERS:
            value = settings[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < float("inf"):
                raise ValueError(f"controller {cls.name}: {name} must be a number, 0 or more")
        if settings["horizon_s"] < HORIZONS_S[-1] or settings["horizon_s"] != round(settings["horizon_s"]):
            raise ValueError(f"controller {cls.name}: horizon_s must be whole seconds, {HORIZONS_S[-1]} or more")
        return settings

    def reset(self, network: NetworkInfo) -> None:
        super().reset(network)
        if self.config.interval_s != INTERVAL_S:
            raise ValueError(f"{self.name} decides every {INTERVAL_S} s, with every sensor report")
        self.settings = self.settings_of(self.config)
        roads = Network.from_metadata({"lanes": network.lanes, "signals": network.signals})
        self.model = PlanModel(roads)
        self.lanes = self.model.lanes
        shortest = min(self.config.max_green_s, max(self.config.min_green_s, self.settings["shortest_green_s"]))
        self.planner = Planner(self.model, {junction: Junction(facts) for junction, facts in network.signals.items()},
                               Limits(shortest, self.config.max_green_s, self.settings["longest_red_s"]), round(self.settings["horizon_s"]))
        self.tracker = RoadTracker(roads, yielding_lanes(roads, network.signals))
        # Forecasts only for the network that the model was trained on; elsewhere the last minute is used.
        forecaster = load_arrival_model() if self.settings["forecast"] != "last_minute" else None
        self.forecaster = forecaster if forecaster and knows_network(forecaster, network.spec) else None
        self.features = FeatureBuilder(network.lanes)
        self._arrived = [np.zeros(len(self.lanes))]     # cars counted in since the start, one row per sensor report
        self._red_s = dict.fromkeys(self.lanes, 0.0)

    # ------------------------------------------------------------ what it knows

    def _observe(self, snapshot: Snapshot) -> None:
        # Checks that no report is missing.
        self.features.add(snapshot.sensor_time_s, snapshot.sensors, snapshot.lane_signals)
        self.tracker.add(INTERVAL_S, snapshot.sensors, snapshot.lane_signals, snapshot.queues)
        self._arrived.append(self._arrived[-1] + [snapshot.sensors[lane].advance.vehicle_count for lane in self.lanes])
        for lane in self.lanes:
            waiting = self._red_s[lane] > 0 or snapshot.queues[lane].queue >= WAITING_FROM
            self._red_s[lane] = self._red_s[lane] + INTERVAL_S if waiting and snapshot.lane_signals[lane].signal != "green" else 0.0

    def first_car_waits_s(self, snapshot: Snapshot) -> np.ndarray:
        """Per lane: how long its first car has been there, beyond the time it takes to drive to the stop
        line. Cars leave in the order in which they were counted in."""
        arrived, result = np.array(self._arrived), np.zeros(len(self.lanes))
        for i, lane in enumerate(self.lanes):
            on_the_road = snapshot.queues[lane].vehicles
            if on_the_road > 0:
                before_it = arrived[-1, i] - on_the_road
                report = int(np.searchsorted(arrived[:, i], before_it, side="right"))    # the one that counted it
                driving_s = self.model.network.lanes[lane].distance_m / self.model.p.drive_speed_mps
                result[i] = max(0.0, (len(arrived) - report) * INTERVAL_S - driving_s)
        return result

    def arrivals(self) -> list[np.ndarray]:
        """Cars per second that will arrive, second x lane; one forecast or several."""
        seconds = self.planner.horizon_s
        if self.forecaster is None or not self.features.ready:
            reports = min(LAST_MINUTE_S // INTERVAL_S, len(self._arrived) - 1)
            return [np.tile((self._arrived[-1] - self._arrived[-1 - reports]) / (reports * INTERVAL_S), (seconds, 1))]
        prediction = self.forecaster.predict(self.features.features())
        chosen = [prediction.expected] if self.settings["forecast"] == "expected" else [prediction.low, prediction.expected, prediction.high]
        result = []
        for numbers in chosen:          # lane x horizon; after the last horizon it goes on with the average
            rates = np.array([per_second(row, HORIZONS_S) for row in numbers]).T
            average = np.tile(numbers[:, -1] / HORIZONS_S[-1], (seconds - HORIZONS_S[-1], 1))
            result.append(np.concatenate([rates, average]))
        return result

    # ------------------------------------------------------------ decisions

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        if snapshot.sensor_time_s is None:
            return []
        self._observe(snapshot)
        leaving = np.array([snapshot.sensors[lane].stop.vehicle_count / INTERVAL_S for lane in self.lanes])
        situation = Situation(
            start=self.tracker.start(), arrivals=self.arrivals(),
            entering=self.model.flows @ leaving,        # crossing a junction right now
            weights=1 + self.settings["long_wait_weight"] * self.first_car_waits_s(snapshot) / 60,
            red_s=self._red_s)
        signals = {junction: Signal(s.phase_index, s.time_in_phase_s, s.remaining_s) for junction, s in snapshot.signals.items()}
        return [GreenDurationCommand(junction, remaining)
                for junction, remaining in self.planner.decide(snapshot.time_s, signals, situation).items()]
