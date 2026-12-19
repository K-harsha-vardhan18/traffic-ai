"""Simulate the training and tuning seeds for forecasting (decision 0016).

    python -m traffic_simulation.collect --output artifacts/forecast-runs

Every seed is run twice: with the fixed signals, and with a random green time for every green
phase, so that a forecast trained on the data keeps working when a controller changes the
signals. Only what forecasting may read is kept: ``metadata.json``, ``detectors.jsonl``,
``signals.jsonl`` and ``summary.json``. Test seeds are refused (change 3).

``--exact`` also keeps ``updates.jsonl``, which has the true number of vehicles and the true queue
of every lane in every second, and ``full_roads.json``, how many cars were on a lane whenever it became
full (decision 0022). They are only for checking the queueing model against SUMO (change 4, decision
0019), never an input for forecasts or controllers.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict
import os
from pathlib import Path
import random
import sys
import tempfile
from uuid import NAMESPACE_URL, uuid5

from .backend import TraCIBackend
from .controllers import Controller, ControllerConfig, FixedTimeController, GreenDurationCommand, Snapshot
from .fullroads import FullRoads
from .live import LiveUpdates
from .rundir import row_writer, write_json_atomic
from .runner import Runner
from .scenario import Config, available_scenarios, load_scenario
from .seeds import DEVELOPMENT, require_development, seeds
from .sensors import detector_validator, signal_validator

GREEN_RANGE_S = (10, 60)


class RandomGreenController(Controller):
    """Draws the length of every green phase from the run's seed. Only for collecting data: it is
    not registered, so it cannot be chosen for ordinary runs."""

    name = "random_green"

    def __init__(self, config: ControllerConfig, seed: int):
        super().__init__(config)
        low, high = max(GREEN_RANGE_S[0], config.min_green_s), min(GREEN_RANGE_S[1], config.max_green_s)
        if low < config.interval_s or low > high:
            raise ValueError("the controller's limits leave no room for random greens")
        self._range = (round(low), round(high))
        self._random = random.Random(f"{seed}:green")
        self._drawn: set[str] = set()       # intersections whose current green already has its length

    def decide(self, snapshot: Snapshot) -> list[GreenDurationCommand]:
        commands = []
        for intersection, signal in sorted(snapshot.signals.items()):
            if not signal.is_green:
                self._drawn.discard(intersection)
            elif intersection not in self._drawn:
                self._drawn.add(intersection)
                length = self._random.randint(*self._range)
                commands.append(GreenDurationCommand(intersection, length - signal.time_in_phase_s))
        return commands


CONTROLLERS = {
    FixedTimeController.name: lambda config: FixedTimeController(config.controller),
    RandomGreenController.name: lambda config: RandomGreenController(config.controller, config.seed),
}


def run_id(config: Config, controller: str) -> str:
    """The same run always has the same id, so the same seed gives the same files."""
    return str(uuid5(NAMESPACE_URL, f"traffic-ai:forecast:{config.source_sha256}:{config.seed}:{config.duration:g}:{controller}"))


def collect_run(config: Config, controller: str, directory: Path, check_seeds=require_development,
                exact: bool = False) -> dict:
    """Simulate one run into a new directory; returns its summary. ``exact`` keeps updates.jsonl too.

    Only the final test (``traffic_forecasting.final_test``) passes another ``check_seeds``."""
    check_seeds([config.seed])
    directory.mkdir(parents=True, exist_ok=False)
    identifier = run_id(config, controller)
    # SUMO's own files, including the drawn demand with the future in it, are not kept.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work, \
            (directory / "detectors.jsonl").open("w", encoding="utf-8", newline="\n") as detectors, \
            (directory / "signals.jsonl").open("w", encoding="utf-8", newline="\n") as signals, \
            ((directory / "updates.jsonl").open("w", encoding="utf-8", newline="\n") if exact else nullcontext()) as updates:
        backend = TraCIBackend(work)
        runner = Runner(config, backend, lambda row: None, run_id=identifier, controller=CONTROLLERS[controller](config),
                        emit_detector=row_writer(detectors, detector_validator()),
                        emit_signal=row_writer(signals, signal_validator()))
        full = None
        try:
            runner.start()
            if exact:
                live, full = LiveUpdates(identifier, row_writer(updates)), FullRoads.from_backend(backend, config.step_length)
                runner.after_step = lambda *step: (live.after_step(*step), full.after_step(*step))
            while runner.state == "running":
                runner.step()
        finally:
            runner.stop()
    recorded = asdict(config)
    recorded["controller"]["type"] = controller
    write_json_atomic(directory / "metadata.json", {
        "config": recorded, "run_id": identifier, "sumo_version": backend.metadata["sumo_version"],
        "lanes": backend.metadata["lanes"], "signals": backend.metadata["signals"]})
    if full is not None:
        write_json_atomic(directory / "full_roads.json", full.document())
    summary = runner.summary()
    write_json_atomic(directory / "summary.json", summary)
    return summary


def _job(job) -> tuple[str, dict]:
    config, controller, directory, check_seeds, exact = job
    return directory.name, collect_run(config, controller, directory, check_seeds, exact)


def collect(output: Path, seed_list, scenario: str = "varied", duration: float | None = None,
            controllers=tuple(CONTROLLERS), workers: int = 1, report=lambda name, summary: None,
            check_seeds=require_development, exact: bool = False) -> None:
    check_seeds(seed_list)                  # before anything is simulated
    output.mkdir(parents=True, exist_ok=False)
    jobs = [(load_scenario(scenario, seed=seed, duration=duration), controller, output / f"{seed}-{controller}", check_seeds, exact)
            for seed in seed_list for controller in controllers]
    if workers == 1:
        for job in jobs:
            report(*_job(job))
        return
    with ProcessPoolExecutor(workers) as pool:
        for result in pool.map(_job, jobs):
            report(*result)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_simulation.collect",
                                     description="Simulate training and tuning seeds for forecasting")
    parser.add_argument("--output", type=Path, required=True, help="New directory for all runs")
    parser.add_argument("--scenario", choices=available_scenarios(), default="varied")
    parser.add_argument("--seeds", type=int, nargs="+", help="Default: every training and tuning seed")
    parser.add_argument("--duration", type=float, help="Default: the scenario's own duration")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--exact", action="store_true",
                        help="Also keep updates.jsonl with the true queues, for checking the queueing model")
    args = parser.parse_args(argv)
    chosen = args.seeds or [seed for split in DEVELOPMENT for seed in seeds(split)]
    try:
        collect(args.output.resolve(), chosen, args.scenario, args.duration, workers=args.workers, exact=args.exact,
                report=lambda name, summary: print(
                    f"{name}: {summary['status']}, {summary['departed_vehicles']} vehicles, "
                    f"{summary['teleports_started']} teleports, {summary['colliding_vehicles']} in collisions",
                    file=sys.stderr, flush=True))
    except Exception as exc:
        print(f"Collection failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
