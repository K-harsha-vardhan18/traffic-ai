"""Choose the settings of the baseline controllers on the tuning seeds (decision 0020).

    python -m traffic_simulation.tune --output artifacts/tuning --workers 8

Every combination below runs on all ten tuning seeds of ``varied``; the one with the lowest average
delay wins. The grid was fixed in decision 0020 before the first run. The result, baselines.json, is
committed next to this file.
"""
from __future__ import annotations

import argparse
from itertools import product
import os
from pathlib import Path
import sys
from typing import Any, Callable, Mapping, Sequence

from .baselines import SETTINGS_FORMAT
from .compare import REFERENCE, mean_and_interval, run_all, summarize, table
from .rundir import write_json_atomic
from .scenario import load_scenario
from .seeds import HeldOutSeedError, seeds, split_of

SCENARIO = "varied"
GRID: dict[str, dict[str, tuple[float, ...]]] = {
    "webster": {"traffic_factor": (1.0, 1.2, 1.4, 1.6)},
    "reactive": {"queue_gone_at": (0, 2), "busy_from": (1, 2, 3)},
    "max_pressure": {"shortest_green_s": (10, 15, 20), "switch_factor": (1.3, 2, 3)},
    "actuated": {"shortest_green_s": (5, 10), "longest_gap_s": (2, 3, 4, 5)},
}


def combinations(grid: Mapping[str, Sequence[float]]) -> list[dict[str, float]]:
    return [dict(zip(grid, values)) for values in product(*grid.values())]


def tune(chosen_seeds: Sequence[int], duration: float | None = None, workers: int = 1, grid=GRID,
         report: Callable[[dict], None] = lambda run: None, scenario: str = SCENARIO) -> dict[str, Any]:
    """The content of baselines.json."""
    refused = [seed for seed in chosen_seeds if split_of(seed) != "tuning"]
    if refused or not chosen_seeds:
        raise HeldOutSeedError(f"settings are chosen on tuning seeds only, not {refused or 'without seeds'}")
    tried = [(name, settings) for name, values in grid.items() for settings in combinations(values)]
    configs = [load_scenario(scenario, seed=seed, duration=duration, controller_type=name, controller_settings=settings)
               for name, settings in [(REFERENCE, {}), *tried] for seed in chosen_seeds]
    runs = run_all(configs, workers, report)
    count = len(chosen_seeds)
    parts = [runs[k:k + count] for k in range(0, len(runs), count)]
    reference, parts = parts[0], parts[1:]
    best: dict[str, tuple[float, int]] = {}
    results: dict[str, list[dict[str, Any]]] = {name: [] for name in grid}
    for k, ((name, settings), part) in enumerate(zip(tried, parts, strict=True)):
        delay, interval = mean_and_interval([run["mean_delay_s"] for run in part])
        results[name].append({"settings": settings, "mean_delay_s": round(delay, 2),
                              "mean_delay_interval_s": None if interval is None else round(interval, 2)})
        best[name] = min(best.get(name, (float("inf"), -1)), (delay, k))
    winners = reference + [run for _, k in best.values() for run in parts[k]]
    return {"format": SETTINGS_FORMAT, "settings": {name: tried[k][1] for name, (_, k) in best.items()},
            "tuned_on": {"scenario_id": scenario, "seeds": list(chosen_seeds), "duration_s": configs[0].duration, "measure": "mean_delay_s"},
            "tuning_scores": summarize(winners), "tried": results}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_simulation.tune", description="Tune the baseline controllers")
    parser.add_argument("--output", type=Path, required=True, help="New directory for baselines.json")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)
    try:
        args.output.mkdir(parents=True, exist_ok=False)
        document = tune(seeds("tuning"), workers=args.workers, report=lambda run: print(
            f"{run['controller']} {run['settings']} {run['seed']}: {run['mean_delay_s']:.1f} s", file=sys.stderr, flush=True))
        write_json_atomic(args.output / "baselines.json", document)
    except Exception as exc:
        print(f"Tuning failed: {exc}", file=sys.stderr)
        return 1
    for name, results in document["tried"].items():
        for result in sorted(results, key=lambda r: r["mean_delay_s"]):
            mark = "*" if result["settings"] == document["settings"][name] else " "
            print(f"{mark} {name:14}{result['mean_delay_s']:7.1f} s  {result['settings']}")
    print(table(document["tuning_scores"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
