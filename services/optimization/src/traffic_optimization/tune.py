"""Choose the settings of the predictive controller on the tuning seeds (decision 0021).

    python -m traffic_optimization.tune --output artifacts/predictive-tuning --workers 8

The same method as for the other controllers (traffic_simulation.tune, decision 0020): every combination
of the grid runs on all ten tuning seeds of ``varied``, and the lowest average delay wins. The grid was
fixed in decision 0021 before the first run. The winner then also runs with the other kinds of forecast
(change 5). The result, predictive.json, is committed next to this file.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Any, Callable, Sequence

from traffic_simulation.compare import REFERENCE, mean_and_interval, run_all, summarize, table
from traffic_simulation.rundir import write_json_atomic
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import seeds
from traffic_simulation.tune import SCENARIO, tune as tune_controllers

from .controller import FORECASTS, SETTINGS_FORMAT, PredictiveController

NAME = PredictiveController.name
GRID: dict[str, tuple[float | str, ...]] = {
    "long_wait_weight": (0, 0.25, 0.5, 0.75), "horizon_s": (60, 90), "shortest_green_s": (5, 10),
    "longest_red_s": (120,), "forecast": ("expected",)}         # fixed: change 6, and compared afterwards


def tune(chosen_seeds: Sequence[int], duration: float | None = None, workers: int = 1, grid=GRID,
         report: Callable[[dict], None] = lambda run: None, scenario: str = SCENARIO) -> dict[str, Any]:
    """The content of predictive.json. Refuses all seeds but tuning seeds."""
    result = tune_controllers(chosen_seeds, duration, workers, {NAME: grid}, report, scenario)
    settings = result["settings"][NAME]
    compared = {}
    for forecast in FORECASTS:
        configs = [load_scenario(scenario, seed=seed, duration=duration, controller_type=NAME,
                                 controller_settings=settings | {"forecast": forecast}) for seed in chosen_seeds]
        compared[forecast] = run_all(configs, workers, report)
    rows = []
    for forecast, runs in compared.items():
        delay, interval = mean_and_interval([run["mean_delay_s"] for run in runs])
        change, width = mean_and_interval([run["mean_delay_s"] - other["mean_delay_s"] for run, other in zip(runs, compared["expected"])])
        rows.append({"forecast": forecast, "mean_delay_s": round(delay, 2), "mean_delay_interval_s": None if interval is None else round(interval, 2),
                     "change_to_expected_s": round(change, 2), "change_interval_s": None if width is None else round(width, 2)})
    best = min(rows, key=lambda row: row["mean_delay_s"])["forecast"]       # the expected one wins a tie: it comes first
    reference = run_all([load_scenario(scenario, seed=seed, duration=duration, controller_type=REFERENCE) for seed in chosen_seeds],
                        workers, report)
    return {"format": SETTINGS_FORMAT, "settings": settings | {"forecast": best}, "tuned_on": result["tuned_on"],
            "tuning_scores": summarize(compared[best] + reference), "tried": result["tried"][NAME], "forecasts": rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_optimization.tune", description="Tune the predictive controller")
    parser.add_argument("--output", type=Path, required=True, help="New directory for predictive.json")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)
    try:
        args.output.mkdir(parents=True, exist_ok=False)
        document = tune(seeds("tuning"), workers=args.workers, report=lambda run: print(
            f"{run['controller']} {run['settings']} {run['seed']}: {run['mean_delay_s']:.1f} s", file=sys.stderr, flush=True))
        write_json_atomic(args.output / "predictive.json", document)
    except Exception as exc:
        print(f"Tuning failed: {exc}", file=sys.stderr)
        return 1
    for row in sorted(document["tried"], key=lambda r: r["mean_delay_s"]):
        print(f"{row['mean_delay_s']:7.1f} s  {row['settings']}")
    for row in document["forecasts"]:
        width = row["change_interval_s"]
        print(f"forecast {row['forecast']:12}{row['mean_delay_s']:7.1f} s  {row['change_to_expected_s']:+.1f} s" + (f" +- {width:.1f}" if width is not None else ""))
    print(table(document["tuning_scores"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
