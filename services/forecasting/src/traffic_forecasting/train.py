"""Train the arrival model and score it on the tuning seeds (decision 0017):

    python -m traffic_forecasting.train --dataset artifacts/forecast-dataset --output artifacts/forecast-model
"""
import argparse
from pathlib import Path
import sys

import numpy as np

from .dataset import load as load_dataset
from .model import DEFAULT_VERSION, save, train
from .scores import score, table


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_forecasting.train", description="Train the arrival model")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True,
                        help="New directory for the model (in a directory named after its version) and predictions.npz")
    parser.add_argument("--version", default=DEFAULT_VERSION)
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise FileExistsError(f"{args.output} already exists")
        dataset = load_dataset(args.dataset)
        model = train(dataset, args.version)
        # Everything below only looks at seeds the model has not seen.
        rows = dataset.rows("tuning")
        if rows.any():
            arrays = {name: values[rows] for name, values in dataset.arrays.items()}
            prediction = model.predict(arrays["features"])
            controllers = np.array([run["controller_type"] for run in dataset.document["runs"]])[arrays["run"]]
            scenarios = np.array([run["scenario_id"] for run in dataset.document["runs"]])[arrays["run"]]
            scores = score(prediction, arrays["targets"], arrays["features"], arrays["seed"], controllers, scenarios)
            model.document["tuning_scores"] = scores
        save(model, args.output / model.version)
        if rows.any():
            np.savez_compressed(args.output / "predictions.npz", **{name: arrays[name] for name in ("run", "seed", "lane", "time_s", "targets")},
                                expected=prediction.expected.astype(np.float32), low=prediction.low.astype(np.float32),
                                high=prediction.high.astype(np.float32))
            print(table(scores))
    except Exception as exc:
        print(f"Training failed: {exc}", file=sys.stderr)
        return 1
    print(f"{model.version}: {model.document['training']['rows']} rows from {len(model.document['training']['seeds'])} training seeds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
