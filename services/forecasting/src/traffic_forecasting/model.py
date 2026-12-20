"""The arrival model (decision 0017): training, saving, loading and predicting.

For every lane and for the next 15, 30, 45 and 60 s, the model gives the number of vehicles that
will have passed the ``advance`` sensor by then: the expected number, and a low and a high value
that should hold the true number in 80% of cases.

It may be fitted on training seeds only (change 3). A saved model lists those seeds, and a model
that lists any other seed cannot be loaded.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID, uuid5

import numpy as np
import xgboost as xgb

from traffic_simulation.rundir import write_json_atomic
from traffic_simulation.seeds import require_training

from .dataset import BLOCKS, Dataset
from .features import BLOCK_S, FEATURES

FORMAT = "traffic-ai/arrival-model@1"
SCHEMA_VERSION = "2.0.0"            # TrafficForecast contract
MODELS_DIR = Path(__file__).parent / "models"
DEFAULT_VERSION = "arrivals-2"
HORIZONS_S = tuple(BLOCK_S * (k + 1) for k in range(BLOCKS))
LOW, HIGH = 0.1, 0.9
RANGE_PERCENT = round(100 * (HIGH - LOW))
EXPECTED_FILES = tuple(f"expected-{end - BLOCK_S}-{end}s.ubj" for end in HORIZONS_S)     # arrivals per block
RANGE_FILES = tuple(f"range-{end}s.ubj" for end in HORIZONS_S)                           # arrivals until then


@dataclass(frozen=True)
class Settings:
    """Compared by cross-validation inside the training seeds (decision 0017)."""
    rounds: int = 300
    max_depth: int = 5
    learning_rate: float = 0.05
    min_child_weight: float = 100
    subsample: float = 0.8
    colsample_bytree: float = 0.5
    seed: int = 1
    threads: int = 8                # fixed: another number gives slightly different trees

    def parameters(self) -> dict[str, Any]:
        return {"tree_method": "hist", "max_depth": self.max_depth, "learning_rate": self.learning_rate,
                "min_child_weight": self.min_child_weight, "subsample": self.subsample,
                "colsample_bytree": self.colsample_bytree, "seed": self.seed, "nthread": self.threads}


@dataclass(frozen=True)
class Prediction:
    """Vehicles until each horizon, as row x horizon."""
    expected: np.ndarray
    low: np.ndarray
    high: np.ndarray


class ArrivalModel:
    def __init__(self, expected: list[xgb.Booster], ranges: list[xgb.Booster], document: dict[str, Any]):
        self.expected, self.ranges, self.document = expected, ranges, document

    @property
    def version(self) -> str:
        return self.document["version"]

    def predict(self, features: np.ndarray) -> Prediction:
        """``features``: one row per lane, columns in the order of FEATURES."""
        if features.ndim != 2 or features.shape[1] != len(FEATURES):
            raise ValueError(f"expected rows of {len(FEATURES)} features, not an array of shape {features.shape}")
        data = xgb.DMatrix(features.astype(np.float32), feature_names=list(FEATURES))
        # Blocks add up to the totals until each horizon.
        expected = np.cumsum([model.predict(data).astype(float) for model in self.expected], axis=0).T
        ranges = np.stack([np.sort(model.predict(data).astype(float), axis=1) for model in self.ranges], axis=1)
        # More time never means fewer arrivals, and the expected number lies inside the range.
        low = np.minimum(np.maximum.accumulate(np.maximum(ranges[:, :, 0], 0), axis=1), expected)
        high = np.maximum(np.maximum.accumulate(ranges[:, :, 1], axis=1), expected)
        return Prediction(expected, low, high)


# ---------------------------------------------------------------- training

def fit(features: np.ndarray, targets: np.ndarray, seeds: np.ndarray, settings: Settings = Settings(),
        weights: np.ndarray | None = None) -> tuple[list[xgb.Booster], list[xgb.Booster]]:
    """The eight boosters. ``seeds`` names each row's seed; any but a training seed is refused. ``weights``:
    how much each row counts (all alike if None)."""
    if not len(features) == len(targets) == len(seeds) or len(seeds) == 0:
        raise ValueError("training needs rows, with one target row and one seed each")
    require_training(np.unique(seeds).tolist())
    names, parameters = list(FEATURES), settings.parameters()
    until = np.cumsum(targets, axis=1)

    def train(target, **objective) -> xgb.Booster:
        return xgb.train(parameters | objective, xgb.DMatrix(features, target.astype(float), weight=weights, feature_names=names),
                         settings.rounds)

    return ([train(targets[:, k], objective="count:poisson") for k in range(BLOCKS)],
            [train(until[:, k], objective="reg:quantileerror", quantile_alpha=np.array([LOW, HIGH])) for k in range(BLOCKS)])


def train(dataset: Dataset, version: str = DEFAULT_VERSION, settings: Settings = Settings()) -> ArrivalModel:
    """Fit on the dataset's training rows; its tuning rows are not used."""
    rows = dataset.rows("train")
    arrays = {name: dataset.arrays[name][rows] for name in ("features", "run", "targets", "seed")}
    # Every scenario counts alike, however many lanes its network has (decision 0024): the grid has 8 times
    # as many as the corridor and would otherwise decide almost alone what the model learns.
    scenario = np.array([run["scenario_id"] for run in dataset.document["runs"]])[arrays["run"]]
    names, counts = np.unique(scenario, return_counts=True)
    share = {name: len(scenario) / (len(names) * count) for name, count in zip(names.tolist(), counts.tolist())}
    weights = None if len(names) == 1 else np.array([share[name] for name in names.tolist()])[np.searchsorted(names, scenario)]
    expected, ranges = fit(arrays["features"], arrays["targets"], arrays["seed"], settings, weights)
    runs = [run for run in dataset.document["runs"] if run["split"] == "train"]
    return ArrivalModel(expected, ranges, {
        "format": FORMAT, "version": version, "horizons_s": list(HORIZONS_S), "range_percent": RANGE_PERCENT,
        "features": list(FEATURES), "settings": asdict(settings),
        "training": {"seeds": np.unique(arrays["seed"]).tolist(), "rows": int(rows.sum()),
                     "scenarios": sorted({run["scenario_id"] for run in runs}),
                     "row_weights": {name: round(value, 6) for name, value in share.items()},
                     "controllers": sorted({run["controller_type"] for run in runs}),
                     "dataset_sha256": dataset.document["data_sha256"]},
        "software": dataset.document["software"] | {"xgboost": xgb.__version__},
    })


# ---------------------------------------------------------------- files

def save(model: ArrivalModel, directory: Path) -> None:
    """Into a new directory named after the model's version."""
    if directory.name != model.version:
        raise ValueError(f"the directory must be named {model.version}")
    directory.mkdir(parents=True, exist_ok=False)
    files = {}
    for name, booster in zip(EXPECTED_FILES + RANGE_FILES, model.expected + model.ranges):
        content = bytes(booster.save_raw("ubj"))
        (directory / name).write_bytes(content)
        files[name] = hashlib.sha256(content).hexdigest()
    write_json_atomic(directory / "model.json", model.document | {"files": files})


def load(directory: Path = MODELS_DIR / DEFAULT_VERSION) -> ArrivalModel:
    """Refuses another format, damaged files, and models fitted on anything but training seeds."""
    document = json.loads((directory / "model.json").read_text(encoding="utf-8"))
    if document["format"] != FORMAT or document["features"] != list(FEATURES) or document["horizons_s"] != list(HORIZONS_S):
        raise ValueError(f"{directory}: made for other features or horizons; train a new model")
    if document["version"] != directory.name:
        raise ValueError(f"{directory}: contains version {document['version']}")
    if not document["training"]["seeds"]:
        raise ValueError(f"{directory}: does not say which seeds it was trained on")
    require_training(document["training"]["seeds"])
    boosters = []
    for name in EXPECTED_FILES + RANGE_FILES:
        content = (directory / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != document["files"].get(name):
            raise ValueError(f"{directory / name}: does not match model.json")
        boosters.append(xgb.Booster(model_file=bytearray(content)))
    return ArrivalModel(boosters[:BLOCKS], boosters[BLOCKS:], document)


# ---------------------------------------------------------------- TrafficForecast contract

def messages(prediction: Prediction, run_id: str, time_s: float, lanes: Mapping[str, str] | list[tuple[str, str]],
             model_version: str) -> list[dict[str, Any]]:
    """TrafficForecast 2.0.0: one per lane and horizon. ``lanes``: (lane, intersection) of every row."""
    pairs = list(lanes.items()) if isinstance(lanes, Mapping) else list(lanes)
    if len(pairs) != len(prediction.expected):
        raise ValueError("one prediction per lane is needed")
    return [{
        "schema_version": SCHEMA_VERSION, "run_id": run_id,
        "forecast_id": str(uuid5(UUID(run_id), f"forecast:{model_version}:{lane}:{time_s:g}:{horizon}")),
        "intersection_id": intersection, "lane_id": lane, "issued_at_simulation_time_s": time_s, "horizon_s": horizon,
        "expected_vehicles": float(prediction.expected[row, k]), "low_vehicles": float(prediction.low[row, k]),
        "high_vehicles": float(prediction.high[row, k]), "range_percent": RANGE_PERCENT, "model_version": model_version,
    } for row, (lane, intersection) in enumerate(pairs) for k, horizon in enumerate(HORIZONS_S)]


def check_forecast(message: Mapping[str, Any]) -> None:
    """The domain rule JSON Schema cannot express; raises ValueError."""
    if not message["low_vehicles"] <= message["expected_vehicles"] <= message["high_vehicles"]:
        raise ValueError(f"{message['lane_id']}: low_vehicles <= expected_vehicles <= high_vehicles must hold")
