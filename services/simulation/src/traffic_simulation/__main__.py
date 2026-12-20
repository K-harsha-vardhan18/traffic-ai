import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .backend import TraCIBackend
from .controllers import all_controllers
from .kpis import KpiCollector, kpi_validator
from .live import LiveUpdates
from .observations import validator
from .runner import Runner
from .rundir import row_writer, write_json_atomic
from .scenario import available_scenarios, load_scenario
from .sensors import detector_validator, signal_validator
from .spillback import SpillbackDetector, check_document as check_spillback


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
    overrides.add_argument("--controller", choices=sorted(all_controllers()))
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("artifacts/simulation"))
    parser.add_argument("--schema", type=Path)
    parser.add_argument("--kpi-window", type=float, default=300,
                        help="KPI window in simulated seconds for kpis.json (default 300)")
    args = parser.parse_args(argv)
    runner = kpis = spillback = None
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
            with (directory / "observations.jsonl").open("w", encoding="utf-8") as observations, \
                    (directory / "diagnostics.jsonl").open("w", encoding="utf-8") as diagnostics, \
                    (directory / "detectors.jsonl").open("w", encoding="utf-8") as detectors, \
                    (directory / "signals.jsonl").open("w", encoding="utf-8") as signals, \
                    (directory / "updates.jsonl").open("w", encoding="utf-8") as updates:
                # What the road sensors measured (DetectorObservation, decision 0014) and the signal
                # each lane saw (SignalObservation, decision 0016).
                runner = Runner(config, backend, validate, row_writer(observations), row_writer(diagnostics),
                                emit_detector=row_writer(detectors, detector_validator()),
                                emit_signal=row_writer(signals, signal_validator()))
                # Replay file: the same SimulationUpdate messages the live WebSocket sends (decision 0007).
                live = LiveUpdates(runner.run_id,
                                   lambda update: updates.write(json.dumps(update, allow_nan=False) + "\n"))
                runner.after_step = live.after_step
                try:
                    runner.start()
                    write_json_atomic(directory / "metadata.json",
                                      {"config": asdict(config), "run_id": runner.run_id, **backend.metadata})
                    # Traffic KPIs (decision 0009); lanes are known once SUMO has started.
                    kpis = KpiCollector(backend.lanes, config.step_length, window_s=args.kpi_window)
                    # Spillback events (decision 0013).
                    spillback = SpillbackDetector.from_backend(backend, config.step_length)
                    runner.after_step = lambda *step: (live.after_step(*step), kpis.after_step(*step),
                                                       spillback.after_step(*step))
                    while runner.state == "running":
                        runner.step()
                        # Flush every step so a live follower (traffic-ingestion follow) sees rows promptly.
                        observations.flush()
                        updates.flush()
                        if runner.steps % 100 == 0:
                            print(f"Simulation {runner.time:g}/{config.duration:g}s", file=sys.stderr)
                except KeyboardInterrupt:
                    runner.stop()
                    live.status_change(runner)
                except BaseException as exc:
                    if runner.state != "failed":
                        runner._fail(exc)
                    live.status_change(runner)
                    raise
        finally:
            # Written only after observations.jsonl is closed: its presence tells a
            # follower that no more observation lines will be appended.
            try:
                if kpis is not None:
                    # A TrafficKpis document (decision 0010), checked before it is written.
                    document = kpis.document(runner.run_id)
                    kpi_validator()(document)
                    write_json_atomic(directory / "kpis.json", document)
                if spillback is not None:
                    document = spillback.document(runner.run_id)
                    check_spillback(document)
                    write_json_atomic(directory / "spillback.json", document)
                # What the controller says about its run (decision 0023).
                said = runner.controller.report() if runner is not None else None
                if said is not None:
                    write_json_atomic(directory / "controller.json", said)
            finally:
                if runner is not None:
                    write_json_atomic(directory / "summary.json", runner.summary())
        print(json.dumps(runner.summary(), indent=2))
        return 0 if runner.state == "completed" else 130
    except Exception as exc:
        print(f"Simulation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
