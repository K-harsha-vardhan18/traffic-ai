"""The experiment comparison: every controller on the same traffic, under two driving models (plan step 28, decision 0026).

    python -m traffic_simulation.experiment run --output artifacts/experiment-dev --workers 12
    python -m traffic_simulation.experiment run --final --this-is-the-final-comparison --output artifacts/experiment-final --workers 12
    python -m traffic_simulation.experiment report --from <dir> [--forecast <final_test report.json>]

``run`` simulates every scenario x driving model x controller x seed (``compare.run_once``) and appends each
finished run to ``runs.jsonl`` at once. Started again with the same directory it continues where it stopped:
runs are deterministic, so finishing an interrupted run is not a second look at the seeds. At the end it
writes ``summary.json``, ``report.md`` and the charts (``report.py``).

Without ``--final`` it uses the tuning seeds (or ``--seeds`` from the training and tuning splits) and may be
run freely. ``--final`` runs the 20 test seeds, once, for the final results: every scenario, driving model
and controller, each for its full duration. It needs ``--this-is-the-final-comparison``, a committed working
tree (the commit is recorded) and a directory that holds nothing or the same experiment. Write it outside
the tracked files (``artifacts/`` is ignored by git), or a restart would find the tree changed; copy the
finished report into ``docs/results/`` afterwards.

``report`` rebuilds the report from ``runs.jsonl`` without simulating, so tables and charts can be fixed
after the final run without touching the test seeds again.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Iterable

from . import report as reporting
from .backend import binary
from .compare import run_once
from .controllers import all_controllers
from .rundir import write_json_atomic
from .scenario import CAR_FOLLOWING, Config, available_scenarios, load_scenario
from .seeds import require_development, require_test, seeds

FORMAT = "traffic-ai/experiment@1"
SUMMARY_FORMAT = "traffic-ai/experiment-summary@1"
SCENARIOS = ("varied", "grid", "grid-jam")
CONFIRMATION = "--this-is-the-final-comparison"
# Rough cost of a run, so that the slowest start first and the last workers do not wait for them.
COST = {"grid-jam": 8, "grid": 2}


# ---------------------------------------------------------------- the plan
def git_state(directory: Path | None = None) -> tuple[str, bool]:
    """(commit, whether the working tree has no changes); ("unknown", False) outside a git checkout."""
    where = str(directory or Path(__file__).resolve().parent)
    try:
        commit = subprocess.check_output(["git", "-C", where, "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
        changes = subprocess.check_output(["git", "-C", where, "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return "unknown", False
    return commit, not changes.strip()


def sumo_version() -> str:
    try:
        return subprocess.check_output([binary("sumo"), "--version"], text=True).splitlines()[0].strip()
    except (OSError, subprocess.CalledProcessError, IndexError):
        return "unknown"


def make_header(final: bool, commit: str, scenarios: Iterable[str] = SCENARIOS, car_following: Iterable[str] = CAR_FOLLOWING,
                controllers: Iterable[str] | None = None, seed_list: Iterable[int] | None = None,
                duration_s: float | None = None, sumo: str = "unknown") -> dict[str, Any]:
    """What the experiment runs. ``--final`` allows only the full plan of decision 0026."""
    header = {"format": FORMAT, "final": final, "commit": commit, "scenarios": list(dict.fromkeys(scenarios)),
              "car_following": list(dict.fromkeys(car_following)),
              "controllers": sorted(dict.fromkeys(controllers or all_controllers())),
              "seeds": sorted(set(seed_list or seeds("test" if final else "tuning"))), "duration_s": duration_s,
              "sumo_version": sumo}
    unknown = set(header["scenarios"]) - set(available_scenarios())
    if unknown:
        raise ValueError(f"unknown scenarios {sorted(unknown)}")
    if set(header["car_following"]) - set(CAR_FOLLOWING):
        raise ValueError(f"car_following must be among {list(CAR_FOLLOWING)}")
    if set(header["controllers"]) - set(all_controllers()):
        raise ValueError(f"unknown controllers {sorted(set(header['controllers']) - set(all_controllers()))}")
    if final:
        require_test(header["seeds"])
        full = {"scenarios": list(SCENARIOS), "car_following": list(CAR_FOLLOWING), "controllers": sorted(all_controllers()),
                "seeds": seeds("test"), "duration_s": None}
        narrowed = [name for name, value in full.items() if header[name] != value]
        if narrowed:
            raise ValueError(f"the final comparison runs the whole plan of decision 0026; not narrowed: {', '.join(narrowed)}")
    else:
        require_development(header["seeds"])
    return header


def plan(header: dict[str, Any]) -> list[Config]:
    """Every run of the experiment, the slowest first."""
    configs = [load_scenario(scenario, seed=seed, duration=header["duration_s"], controller_type=controller, car_following=model)
               for scenario in header["scenarios"] for model in header["car_following"]
               for controller in header["controllers"] for seed in header["seeds"]]
    return sorted(configs, key=lambda c: -COST.get(c.scenario_id, 1) * (4 if c.controller.type == reporting.SUBJECT else 1))


def key_of(run: dict[str, Any]) -> tuple:
    return run["scenario_id"], run["car_following"], run["controller"], run["seed"]


def key_of_config(config: Config) -> tuple:
    return config.scenario_id, config.car_following, config.controller.type, config.seed


def simulate(config: Config, final: bool) -> dict[str, Any]:
    """One run, measured by ``compare.run_once``, with its scenario."""
    run = run_once(config, require_test if final else require_development, final_test=final)
    return {"scenario_id": config.scenario_id, **run}


# ---------------------------------------------------------------- files
def read_runs(directory: Path) -> list[dict[str, Any]]:
    path = directory / "runs.jsonl"
    if not path.exists():
        return []
    lines, runs = path.read_text(encoding="utf-8").splitlines(), []
    for number, line in enumerate(lines, 1):
        if line.strip():
            try:
                runs.append(json.loads(line))
            except json.JSONDecodeError:
                # Only the last line can be cut off (the process stopped while writing); that run is simulated again.
                if number != len(lines):
                    raise ValueError(f"{path}: line {number} is not valid JSON") from None
    return runs


def run_experiment(output: Path, header: dict[str, Any], workers: int = 1,
                   progress: Callable[[dict[str, Any], int, int], None] = lambda run, done, total: None,
                   one: Callable[[Config, bool], dict[str, Any]] = simulate) -> list[dict[str, Any]]:
    """Simulate every run not yet in ``output/runs.jsonl``; returns all runs of the experiment."""
    output.mkdir(parents=True, exist_ok=True)
    header_path = output / "experiment.json"
    if header_path.exists():
        before = json.loads(header_path.read_text(encoding="utf-8"))
        if before != header:
            differ = sorted(name for name in set(before) | set(header) if before.get(name) != header.get(name))
            raise ValueError(f"{output} holds another experiment (it differs in {', '.join(differ)}); use a new directory")
    else:
        write_json_atomic(header_path, header)
    configs = plan(header)
    wanted = {key_of_config(config) for config in configs}
    runs = [run for run in read_runs(output) if key_of(run) in wanted]
    done = {key_of(run) for run in runs}
    todo = [config for config in configs if key_of_config(config) not in done]
    total = len(configs)
    # Rewrite the file without a cut-off last line, then append as runs finish.
    lines = "".join(json.dumps(run, separators=(",", ":")) + "\n" for run in runs)
    (output / "runs.jsonl").write_text(lines, encoding="utf-8")
    with (output / "runs.jsonl").open("a", encoding="utf-8") as file:
        def keep(run):
            file.write(json.dumps(run, separators=(",", ":")) + "\n")
            file.flush()
            os.fsync(file.fileno())
            runs.append(run)
            progress(run, len(runs), total)
        if workers == 1:
            for config in todo:
                keep(one(config, header["final"]))
        elif todo:
            with ProcessPoolExecutor(workers) as pool:
                for future in as_completed([pool.submit(one, config, header["final"]) for config in todo]):
                    keep(future.result())
    return runs


def write_report(output: Path, forecast: Path | None = None) -> dict[str, Any]:
    """summary.json, report.md and charts/ from the runs in ``output``; nothing is simulated."""
    header = json.loads((output / "experiment.json").read_text(encoding="utf-8"))
    runs = read_runs(output)
    wanted = {key_of_config(config) for config in plan(header)}
    missing = wanted - {key_of(run) for run in runs}
    if missing:
        raise ValueError(f"{len(missing)} of {len(wanted)} runs are missing; run the experiment again to finish it")
    runs = sorted((run for run in runs if key_of(run) in wanted), key=lambda run: (
        header["scenarios"].index(run["scenario_id"]), header["car_following"].index(run["car_following"]), run["controller"], run["seed"]))
    stored = output / "forecast_final_test.json"
    if forecast is not None:
        write_json_atomic(stored, json.loads(Path(forecast).read_text(encoding="utf-8")))
    forecast_report = json.loads(stored.read_text(encoding="utf-8")) if stored.exists() else None
    analysis = reporting.analyse(runs)
    (output / "charts").mkdir(exist_ok=True)
    chart_files = {}
    for scenario, part in analysis.items():
        drawn = reporting.charts(scenario, part)
        for name, svg in drawn.items():
            (output / "charts" / name).write_text(svg, encoding="utf-8")
        chart_files[scenario] = list(drawn)
    summary = {**header, "format": SUMMARY_FORMAT, "experiment_format": header["format"], "results": analysis,
               "rank_changes": reporting.rank_changes(analysis), "not_winning": reporting.not_winning(analysis),
               "forecast_final_test": None if forecast_report is None else stored.name}
    write_json_atomic(output / "summary.json", summary)
    (output / "report.md").write_text(reporting.markdown(header, analysis, chart_files, forecast_report), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- command line
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_simulation.experiment", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Simulate (or finish) an experiment, then write its report")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--final", action="store_true", help="The final comparison on the test seeds, once")
    run.add_argument(CONFIRMATION, action="store_true", dest="confirmed",
                     help="Confirms that nothing is changed after seeing the final results")
    run.add_argument("--scenarios", nargs="+", choices=available_scenarios(), default=list(SCENARIOS))
    run.add_argument("--car-following", nargs="+", choices=CAR_FOLLOWING, default=list(CAR_FOLLOWING))
    run.add_argument("--controllers", nargs="+", choices=sorted(all_controllers()))
    run.add_argument("--seeds", type=int, nargs="+", help="Not with --final. Default: the tuning seeds")
    run.add_argument("--duration", type=float, help="Not with --final. Default: each scenario's own duration")
    run.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    run.add_argument("--forecast", type=Path, help="report.json of traffic_forecasting.final_test, for the report")
    rebuild = commands.add_parser("report", help="Rebuild the report of an experiment without simulating")
    rebuild.add_argument("--from", type=Path, required=True, dest="directory")
    rebuild.add_argument("--forecast", type=Path, help="report.json of traffic_forecasting.final_test")
    args = parser.parse_args(argv)
    try:
        if args.command == "report":
            write_report(args.directory, args.forecast)
            print(f"Report: {args.directory / 'report.md'}")
            return 0
        if args.final:
            if not args.confirmed:
                parser.error(f"the test seeds may be used once, for the final comparison; confirm with {CONFIRMATION}")
            if args.seeds or args.duration:
                parser.error("--final runs every test seed for the full duration: leave out --seeds and --duration")
            commit, clean = git_state()
            if commit == "unknown" or not clean:
                raise ValueError("the final comparison runs only from a committed working tree, so its commit says what produced it")
        else:
            commit, clean = git_state()
            commit += "" if clean else " (with uncommitted changes)"
        header = make_header(args.final, commit, args.scenarios, args.car_following, args.controllers, args.seeds,
                             args.duration, sumo_version())
        runs = run_experiment(args.output, header, args.workers, lambda run, done, total: print(
            f"[{done}/{total}] {run['scenario_id']} {run['car_following']} {run['seed']} {run['controller']}: "
            f"{run['mean_delay_s']:.1f} s", file=sys.stderr, flush=True))
        write_report(args.output, args.forecast)
    except Exception as exc:
        print(f"Experiment failed: {exc}", file=sys.stderr)
        return 1
    print(f"{len(runs)} runs; report: {args.output / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
