"""How good a forecast is, next to two simple ones (decision 0017)."""
from __future__ import annotations

from typing import Any

import numpy as np

from .features import BLOCK_S, FEATURES, HISTORY_S
from .model import HORIZONS_S, Prediction

LONG_QUEUE = 16                     # the same limit as the dashboard's red level (decision 0011)


def _column(features: np.ndarray, name: str) -> np.ndarray:
    return features[:, FEATURES.index(name)].astype(float)


def simple_forecasts(features: np.ndarray) -> dict[str, np.ndarray]:
    """Vehicles until each horizon, as row x horizon."""
    blocks = np.column_stack([_column(features, f"arrivals_15s_lag{k + 1}") for k in range(len(HORIZONS_S))])
    per_second = _column(features, f"arrivals_{HISTORY_S}s") / HISTORY_S
    return {"last_period": np.cumsum(blocks, axis=1),                       # as many as in the last 15, 30, ... s
            "average_5min": np.outer(per_second, HORIZONS_S)}


def _percent(condition: np.ndarray) -> float:
    return round(100 * float(condition.mean()), 1)


def _group(prediction: Prediction, actual: np.ndarray, simple: dict[str, np.ndarray], rows: np.ndarray) -> dict[str, Any]:
    horizons = {}
    for k, horizon in enumerate(HORIZONS_S):
        true = actual[rows, k]
        expected, low, high = (values[rows, k] for values in (prediction.expected, prediction.low, prediction.high))
        error = lambda forecast: round(float(np.abs(forecast - true).mean()), 4)
        horizons[str(horizon)] = {
            "mean_arrivals": round(float(true.mean()), 4),
            "mae": {"model": error(expected), **{name: error(values[rows, k]) for name, values in simple.items()}},
            "bias": round(float((expected - true).mean()), 4),
            "below_range_percent": _percent(true < low), "inside_range_percent": _percent((true >= low) & (true <= high)),
            "above_range_percent": _percent(true > high), "range_width": round(float((high - low).mean()), 4)}
    return {"rows": int(rows.sum()), "horizons_s": horizons}


def score(prediction: Prediction, targets: np.ndarray, features: np.ndarray, seeds: np.ndarray,
          controllers: np.ndarray, scenarios: np.ndarray | None = None) -> dict[str, Any]:
    """Errors in vehicles until each horizon. ``targets`` are arrivals per block, as in the dataset.
    With ``scenarios``, also for each scenario (``scenario:<id>``; decision 0024)."""
    actual, simple = np.cumsum(targets, axis=1).astype(float), simple_forecasts(features)
    entry = _column(features, "is_entry") == 1
    by_scenario = {} if scenarios is None else {f"scenario:{name}": scenarios == name for name in sorted(set(scenarios.tolist()))}
    groups = {"all": np.ones(len(seeds), dtype=bool), **(by_scenario if len(by_scenario) > 1 else {}),
              **{name: controllers == name for name in sorted(set(controllers.tolist()))},
              "entry_roads": entry, "between_junctions": ~entry, "long_queues": _column(features, "queue") >= LONG_QUEUE}
    last = len(HORIZONS_S) - 1
    per_seed = {}
    for seed in np.unique(seeds).tolist():
        result = _group(prediction, actual, simple, seeds == seed)["horizons_s"][str(HORIZONS_S[last])]
        per_seed[str(seed)] = {"mae": result["mae"], "inside_range_percent": result["inside_range_percent"]}
    return {"seeds": np.unique(seeds).tolist(), "block_s": BLOCK_S,
            "groups": {name: _group(prediction, actual, simple, rows) for name, rows in groups.items() if rows.any()},
            f"per_seed_{HORIZONS_S[last]}s": per_seed}


def table(scores: dict[str, Any]) -> str:
    lines = [f"{'':20}{'until':>6}{'arrivals':>10}{'last':>8}{'5 min':>8}{'model':>8}{'below':>8}{'inside':>8}{'above':>8}"]
    for name, group in scores["groups"].items():
        for horizon, s in group["horizons_s"].items():
            lines.append(f"{name:20}{horizon + ' s':>6}{s['mean_arrivals']:10.2f}{s['mae']['last_period']:8.2f}"
                         f"{s['mae']['average_5min']:8.2f}{s['mae']['model']:8.2f}{s['below_range_percent']:7.0f}%"
                         f"{s['inside_range_percent']:7.0f}%{s['above_range_percent']:7.0f}%")
    return "\n".join(lines)
