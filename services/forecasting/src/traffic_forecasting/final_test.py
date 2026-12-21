"""The final score of a finished model on the held-out test seeds (change 3, decision 0017).

    python -m traffic_forecasting.final_test --model <dir> --output <new dir> --this-is-the-final-model

Run this ONCE, for the model of the final comparison (plan step 28). If a model is changed after
its test score was seen, the test seeds are no longer unseen and cannot judge it any more. For
everything before that, use the tuning scores in model.json.

By default it scores every scenario the model was trained on. ``--scenarios`` may add others; their
scores are kept apart, as traffic the model has never seen (decision 0026).
"""
import argparse
import os
from pathlib import Path
import sys

import numpy as np

from traffic_simulation.collect import collect
from traffic_simulation.rundir import write_json_atomic
from traffic_simulation.scenario import available_scenarios
from traffic_simulation.seeds import require_test, seeds

from .dataset import read_run, run_arrays
from .model import load
from .scores import score, table


def trained_scenarios(model) -> list[str]:
    """The scenarios a model learned from; models before decision 0024 learned from ``varied`` only."""
    return list(model.document["training"].get("scenarios", ["varied"]))


def _scores(model, runs) -> dict:
    parts = [run_arrays(run) for run in runs]
    arrays = {name: np.concatenate([part[name] for part in parts]) for name in ("features", "targets", "seed")}
    controllers = np.concatenate([np.full(len(part["seed"]), run.controller) for run, part in zip(runs, parts)])
    scenarios = np.concatenate([np.full(len(part["seed"]), run.scenario_id) for run, part in zip(runs, parts)])
    return score(model.predict(arrays["features"]), arrays["targets"], arrays["features"], arrays["seed"], controllers, scenarios)


def final_test(model_directory: Path, output: Path, duration: float | None = None, workers: int = 1,
               scenarios: list[str] | None = None) -> dict:
    """Simulate every test seed of each scenario, forecast it and write report.json. ``scores`` covers the
    scenarios the model was trained on; ``not_trained_on`` the others, each on its own."""
    model = load(model_directory)
    trained = trained_scenarios(model)
    scenarios = list(dict.fromkeys(scenarios or trained))
    if not set(scenarios) & set(trained):
        raise ValueError(f"score at least one scenario the model was trained on: {', '.join(trained)}")
    runs = {}
    for scenario in scenarios:
        collect(output / "runs" / scenario, seeds("test"), scenario, duration=duration, workers=workers, check_seeds=require_test)
        runs[scenario] = [read_run(directory, check_seeds=require_test) for directory in sorted((output / "runs" / scenario).iterdir())]
    every = [run for own in runs.values() for run in own]
    report = {"model_version": model.version, "model_files": model.document["files"],
              "trained_on_seeds": model.document["training"]["seeds"], "trained_on_scenarios": trained,
              "scenarios": scenarios, "teleports": sum(run.teleports for run in every),
              "colliding_vehicles": sum(run.collisions for run in every),
              "scores": _scores(model, [run for name in scenarios if name in trained for run in runs[name]]),
              "not_trained_on": {name: _scores(model, runs[name]) for name in scenarios if name not in trained}}
    write_json_atomic(output / "report.json", report)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_forecasting.final_test",
                                     description="Score a finished model on the held-out test seeds, once")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--scenarios", nargs="+", choices=available_scenarios(),
                        help="Default: the scenarios the model was trained on; others are scored apart")
    parser.add_argument("--this-is-the-final-model", action="store_true", dest="final",
                        help="Confirms that the model will not be changed after seeing this score")
    args = parser.parse_args(argv)
    if not args.final:
        parser.error("the test seeds may be used once, for the final model; confirm with --this-is-the-final-model")
    try:
        report = final_test(args.model, args.output.resolve(), workers=args.workers, scenarios=args.scenarios)
    except Exception as exc:
        print(f"Final test failed: {exc}", file=sys.stderr)
        return 1
    print(table(report["scores"]))
    for name, scores in report["not_trained_on"].items():
        print(f"\nNot trained on: {name}")
        print(table(scores))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
