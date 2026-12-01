import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

from .backend import TraCIBackend
from .controllers import CONTROLLERS
from .observations import validator
from .runner import Runner
from .scenario import available_scenarios, load_scenario


def write_json_atomic(path: Path, value) -> None:
    """Write JSON to a temporary file, then rename, so readers never see a partial file."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="SUMO simulation of a code-generated signalized network")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--scenario", choices=available_scenarios(), default=None,
                        help="Registered scenario name (default: medium)")
    source.add_argument("--config", type=Path, default=None, help="Scenario YAML file instead of a registered name")
    overrides = parser.add_argument_group("overrides (default: the scenario's own values)")
    overrides.add_argument("--duration", type=float)
    overrides.add_argument("--seed", type=int)
    overrides.add_argument("--step-length", type=float)
    overrides.add_argument("--time-to-teleport", type=float,
                           help="SUMO teleport threshold in seconds; -1 disables teleports")
    overrides.add_argument("--controller", choices=sorted(CONTROLLERS))
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("artifacts/simulation"))
    parser.add_argument("--schema", type=Path)
    args = parser.parse_args(argv)
    runner = None
    try:
        config = load_scenario(name=None if args.config else (args.scenario or "medium"), path=args.config,
                               duration=args.duration, seed=args.seed, step_length=args.step_length,
                               time_to_teleport=args.time_to_teleport, controller_type=args.controller,
                               gui=args.gui or None)
        validate = validator(args.schema)
        # Refuse existing output directories rather than overwrite previous runs.
        directory = args.output.resolve()
        directory.mkdir(parents=True, exist_ok=False)
        backend = TraCIBackend(directory)
        try:
            with (directory / "observations.jsonl").open("w", encoding="utf-8") as observations, (directory / "diagnostics.jsonl").open("w", encoding="utf-8") as diagnostics:
                runner = Runner(config, backend, validate,
                                lambda row: observations.write(json.dumps(row, allow_nan=False) + "\n"),
                                lambda row: diagnostics.write(json.dumps(row, allow_nan=False) + "\n"))
                try:
                    runner.start()
                    write_json_atomic(directory / "metadata.json",
                                      {"config": asdict(config), "run_id": runner.run_id, **backend.metadata})
                    while runner.state == "running":
                        runner.step()
                        # Flush every step so a live follower (traffic-ingestion follow) sees rows promptly.
                        observations.flush()
                        if runner.steps % 100 == 0:
                            print(f"Simulation {runner.time:g}/{config.duration:g}s", file=sys.stderr)
                except KeyboardInterrupt:
                    runner.stop()
                except BaseException as exc:
                    if runner.state != "failed":
                        runner._fail(exc)
                    raise
        finally:
            # Written only after observations.jsonl is closed: its presence tells a
            # follower that no more observation lines will be appended.
            if runner is not None:
                write_json_atomic(directory / "summary.json", runner.summary())
        print(json.dumps(runner.summary(), indent=2))
        return 0 if runner.state == "completed" else 130
    except Exception as exc:
        print(f"Simulation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
