import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .backend import TraCIBackend
from .observations import validator
from .runner import Runner
from .scenario import Config


def main(argv=None):
    parser = argparse.ArgumentParser(description="Three-intersection SUMO corridor")
    parser.add_argument("--scenario", choices=["low", "medium", "high"], default="medium")
    parser.add_argument("--duration", type=float, default=600)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--step-length", type=float, default=1)
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--time-to-teleport", type=float, default=-1,
                        help="SUMO teleport threshold in seconds; -1 (default) disables teleports")
    parser.add_argument("--output", type=Path, default=Path("artifacts/simulation"))
    parser.add_argument("--schema", type=Path)
    args = parser.parse_args(argv)
    runner = None
    try:
        config = Config(args.scenario, args.duration, args.seed, args.step_length, args.gui,
                        args.time_to_teleport)
        validate = validator(args.schema)
        # Refuse existing output directories rather than overwrite previous runs.
        directory = args.output.resolve()
        directory.mkdir(parents=True, exist_ok=False)
        backend = TraCIBackend(directory)
        with (directory / "observations.jsonl").open("w", encoding="utf-8") as observations, (directory / "diagnostics.jsonl").open("w", encoding="utf-8") as diagnostics:
            runner = Runner(config, backend, validate,
                            lambda row: observations.write(json.dumps(row, allow_nan=False) + "\n"),
                            lambda row: diagnostics.write(json.dumps(row, allow_nan=False) + "\n"))
            try:
                runner.start()
                (directory / "metadata.json").write_text(json.dumps({"config": asdict(config), "run_id": runner.run_id, **backend.metadata}, indent=2), encoding="utf-8")
                while runner.state == "running":
                    runner.step()
                    if runner.steps % 100 == 0:
                        print(f"Simulation {runner.time:g}/{config.duration:g}s", file=sys.stderr)
            except KeyboardInterrupt:
                runner.stop()
            except BaseException as exc:
                if runner.state != "failed":
                    runner._fail(exc)
                raise
            finally:
                (directory / "summary.json").write_text(json.dumps(runner.summary(), indent=2), encoding="utf-8")
        print(json.dumps(runner.summary(), indent=2))
        return 0 if runner.state == "completed" else 130
    except Exception as exc:
        print(f"Simulation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
