"""Build the forecasting dataset:

    python -m traffic_forecasting --runs artifacts/forecast-runs --output artifacts/forecast-dataset

``--runs`` may name several directories, for example one per scenario (decision 0024).
"""
import argparse
import os
from pathlib import Path
import sys

from .dataset import build, save


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_forecasting", description="Build the forecasting dataset")
    parser.add_argument("--runs", type=Path, nargs="+", required=True, help="Directories with one directory per run")
    parser.add_argument("--output", type=Path, required=True, help="New directory for dataset.npz and dataset.json")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise FileExistsError(f"{args.output} already exists")
        # Every run directory counts: an incomplete or forbidden run stops the build instead of being skipped.
        dataset = build(sorted(path for runs in args.runs for path in runs.iterdir() if path.is_dir()), args.workers)
        save(dataset, args.output)
    except Exception as exc:
        print(f"Dataset failed: {exc}", file=sys.stderr)
        return 1
    document = dataset.document
    print(f"{document['rows']} rows from {len(document['runs'])} runs "
          f"({', '.join(f'{len(seeds)} {split} seeds' for split, seeds in document['seeds'].items())})")
    print(f"data_sha256 {document['data_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
