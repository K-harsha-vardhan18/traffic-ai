"""Forecasts while a simulation runs, and the report that compares them with reality (decision 0018).

:class:`LiveForecaster` is fed the same sensor reports and signals that go to detectors.jsonl and
signals.jsonl, one interval at a time. It works in memory and only reads, so the run itself does not
change. The real number of arrivals is what the ``advance`` sensor counts later.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

import numpy as np

from traffic_simulation.network import NetworkSpec
from traffic_simulation.observations import contract_validator
from traffic_simulation.scenario import Config, load_scenario
from traffic_simulation.seeds import split_of
from traffic_simulation.sensors import LaneSensors, LaneSignal, interval_for

from .features import BLOCK_S, INTERVAL_S, FeatureBuilder
from .model import HORIZONS_S, RANGE_PERCENT, ArrivalModel, Prediction, check_forecast, load, messages
from .scores import simple_forecasts

REPORT_VERSION = "1.0.0"            # ForecastReport contract
DECIMALS = 2


class ForecastsUnavailable(Exception):
    """This run gets no forecasts; the message says why."""


def knows_network(model: ArrivalModel, network: NetworkSpec | None) -> bool:
    """Was the model trained on this road network?"""
    return any(load_scenario(name).network == network for name in model.document["training"]["scenarios"])


def check_run(config: Config, model: ArrivalModel) -> None:
    """Refuse runs the model must not or cannot forecast."""
    if split_of(config.seed) == "test":
        raise ForecastsUnavailable(f"seed {config.seed} is a test seed: its forecasts stay hidden until the final test")
    if interval_for(config.step_length) != INTERVAL_S:
        raise ForecastsUnavailable(f"forecasts need sensor reports every {INTERVAL_S} s, which a step length of "
                                   f"{config.step_length:g} s does not give")
    if not knows_network(model, config.network):
        raise ForecastsUnavailable(f"model {model.version} was not trained on the road network {config.network.id}")


def traffic_kind(config: Config, model: ArrivalModel) -> str:
    training = model.document["training"]
    if config.scenario_id not in training["scenarios"]:
        return "other"
    return "training" if config.seed in training["seeds"] else "unseen"


class LiveForecaster:
    def __init__(self, run_id: str, lane_facts: Mapping[str, Mapping[str, Any]], model: ArrivalModel, traffic: str,
                 emit: Callable[[dict[str, Any]], None] = lambda message: None):
        self.run_id, self.model, self.traffic, self.emit = run_id, model, traffic, emit
        self._builder = FeatureBuilder(lane_facts)
        self.lanes = [(lane, lane_facts[lane]["intersection_id"]) for lane in self._builder.lanes]
        # Vehicles counted per lane since the start, one entry per interval end (the first is time 0).
        self._arrived = [np.zeros(len(self.lanes), dtype=np.int64)]
        self._issued: list[float] = []
        # One lane x horizon array per issue time.
        self._values: dict[str, list[np.ndarray]] = {name: [] for name in
                                                     ("expected", "low", "high", "last_period", "average_5min")}
        self.latest: Prediction | None = None

    def after_step(self, runner, *_) -> None:
        """For ``Runner.after_step``; does something once per sensor interval."""
        sensors = runner.sensors
        if sensors.time_s is not None and sensors.time_s != self._builder.time_s:
            self.add(sensors.time_s, sensors.reports, sensors.signals)

    def add(self, time_s: float, reports: Mapping[str, LaneSensors], signals: Mapping[str, LaneSignal]) -> None:
        """The reports of the interval that ended at ``time_s``; makes a forecast once enough is known."""
        self._builder.add(time_s, reports, signals)
        self._arrived.append(self._arrived[-1] + [reports[lane].advance.vehicle_count for lane, _ in self.lanes])
        if not self._builder.ready:
            return
        features = self._builder.features()
        prediction = self.model.predict(features)
        values = {"expected": prediction.expected, "low": prediction.low, "high": prediction.high,
                  **simple_forecasts(features)}
        for message in messages(prediction, self.run_id, time_s, self.lanes, self.model.version):
            self.emit(message)
        for name, history in self._values.items():
            history.append(values[name])
        self._issued.append(time_s)
        self.latest = prediction

    # ------------------------------------------------------------ report

    def report(self, horizon_s: float | None = None) -> dict[str, Any]:
        """A checked ForecastReport so far, for one horizon or all."""
        document = {
            "schema_version": REPORT_VERSION, "run_id": self.run_id, "model_version": self.model.version,
            "simulation_time_s": self._builder.time_s, "range_percent": RANGE_PERCENT, "traffic": self.traffic,
            "issued_at_s": list(self._issued),
            "horizons": [self._horizon(k) for k, horizon in enumerate(HORIZONS_S) if horizon_s in (None, horizon)]}
        check_report(document)
        return document

    def _horizon(self, k: int) -> dict[str, Any]:
        horizon, count = HORIZONS_S[k], len(self._issued)
        # time x lane
        values = {name: (np.stack([row[:, k] for row in history]) if count else np.zeros((0, len(self.lanes))))
                  for name, history in self._values.items()}
        issued = np.round(np.array(self._issued) / INTERVAL_S).astype(int)
        ahead = horizon // INTERVAL_S
        issued = issued[issued + ahead < len(self._arrived)]     # these have a real number
        known = len(issued)
        arrived = np.stack(self._arrived)
        actual = arrived[issued + ahead] - arrived[issued]
        lanes = []
        for i, (lane, intersection) in enumerate(self.lanes):
            lanes.append({"lane_id": lane, "intersection_id": intersection,
                          **{name: values[name][:, i].round(DECIMALS).tolist() for name in ("expected", "low", "high")},
                          "actual": actual[:, i].tolist() + [None] * (count - known)})
        scores = None
        if known:
            forecast = {name: rows[:known] for name, rows in values.items()}
            error = lambda name: round(float(np.abs(forecast[name] - actual).mean()), DECIMALS)
            inside = (forecast["low"] <= actual) & (actual <= forecast["high"])
            scores = {"forecasts": actual.size, "mean_arrivals": round(float(actual.mean()), DECIMALS),
                      "model_error": error("expected"), "last_period_error": error("last_period"),
                      "average_5min_error": error("average_5min"),
                      "bias": round(float((forecast["expected"] - actual).mean()), DECIMALS),
                      "inside_range_percent": round(100 * float(inside.mean()), 1)}
        return {"horizon_s": horizon, "scores": scores, "lanes": lanes}


def create(config: Config, run_id: str, metadata: Mapping[str, Any],
           emit: Callable[[dict[str, Any]], None] = lambda message: None) -> LiveForecaster:
    """The forecaster of one run; raises ForecastsUnavailable if the run gets no forecasts.

    ``metadata``: what the run writes to metadata.json; its ``lanes`` are the road facts. Every run
    loads its own copy of the model (0.1 s), so parallel runs share nothing."""
    model = load()
    check_run(config, model)
    return LiveForecaster(run_id, metadata["lanes"], model, traffic_kind(config, model), emit)


# ---------------------------------------------------------------- contracts

def check_report(report: Mapping[str, Any]) -> None:
    """The domain rules JSON Schema cannot express; raises ValueError."""
    issued, now = report["issued_at_s"], report["simulation_time_s"]
    if any(b <= a for a, b in zip(issued, issued[1:])) or (issued and issued[-1] > now):
        raise ValueError("issued_at_s must increase and not exceed simulation_time_s")
    horizons = [entry["horizon_s"] for entry in report["horizons"]]
    if sorted(set(horizons)) != horizons:
        raise ValueError("horizons must be in increasing order")
    for entry in report["horizons"]:
        passed = [time + entry["horizon_s"] <= now for time in issued]
        for lane in entry["lanes"]:
            name = f"{lane['lane_id']}, {entry['horizon_s']:g} s"
            if any(len(lane[key]) != len(issued) for key in ("expected", "low", "high", "actual")):
                raise ValueError(f"{name}: every list needs one value per entry of issued_at_s")
            if not all(low <= expected <= high for low, expected, high in zip(lane["low"], lane["expected"], lane["high"])):
                raise ValueError(f"{name}: low <= expected <= high must hold")
            if [value is not None for value in lane["actual"]] != passed:
                raise ValueError(f"{name}: actual must be known exactly when the horizon has passed")
        checked = sum(passed) * len(entry["lanes"])
        if (entry["scores"]["forecasts"] if entry["scores"] else 0) != checked:
            raise ValueError(f"{entry['horizon_s']:g} s: scores must cover the {checked} forecasts with a real number")


def forecast_validator() -> Callable[[Mapping[str, Any]], None]:
    """Checks a TrafficForecast against the shared schema and the domain rule; raises on failure."""
    return contract_validator("TrafficForecast", check_forecast)


def report_validator() -> Callable[[Mapping[str, Any]], None]:
    """Checks a ForecastReport against the shared schema and the domain rules; raises on failure."""
    return contract_validator("ForecastReport", check_report)
