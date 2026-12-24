"""Run several controllers on exactly the same traffic and compare them (decisions 0020, 0021).

    python -m traffic_simulation.compare --output artifacts/comparison --workers 8

Every controller runs every seed. Test seeds are refused: the final comparison (plan step 28) runs
them once. The delay of a vehicle is the time it lost compared with driving freely, plus the time it
waited to enter the network. Vehicles that are still on their way at the end count too; otherwise a
controller that lets fewer vehicles through would look better.

An average can hide that one road pays for the others, so every comparison also shows, per road where
vehicles enter, the delay, the longest wait and how many wait over 5 minutes, and for every road how long
it was red while a vehicle waited (change 6). "Green into a full road" counts the lane-seconds per hour
in which a lane had green and a waiting vehicle while a road behind its junction was full (decision 0022).
"Fallbacks" counts decisions that failed and left the signals on their own program (decision 0023).

How a jam spreads (decision 0025): how long roads between junctions and entry roads were full (blocked,
lane-seconds per hour), how many spillbacks were passed on from a full road to a lane that feeds it, and the
longest chain of roads that filled up one after the other (``spread.py``).

``--car-following IDM`` runs every vehicle with SUMO's IDM instead of Krauss (change 11, decision 0026). The final
comparison on the test seeds is ``traffic_simulation.experiment``.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Callable, Iterable, Mapping, Sequence
import xml.etree.ElementTree as ET

from .backend import TraCIBackend
from .controllers import FixedTimeController, all_controllers
from .fullroads import FullRoads
from .rundir import write_json_atomic
from .runner import Runner
from .scenario import CAR_FOLLOWING, Config, available_scenarios, load_scenario
from .seeds import DEVELOPMENT, require_development, seeds, split_of
from .spillback import SpillbackDetector
from .spread import feeds, spread

FORMAT = "traffic-ai/comparison@6"
REFERENCE = FixedTimeController.name
LONG_WAIT_S = 300
# 97.5% points of Student's t distribution, by degrees of freedom; 1.96 is close enough beyond 30.
T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
       2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


# ---------------------------------------------------------------- one run

def entry_roads(path: Path) -> dict[str, str]:
    """Vehicle -> the road where it enters, from the run's route file."""
    return {v.get("id"): v.find("route").get("edges").split()[0] for v in ET.parse(path).getroot().findall("vehicle")}


class RedWatch:
    """How long each road's lanes were red while a vehicle waited there, at most. For ``Runner.after_step``."""

    def __init__(self, signal_lanes: Mapping[str, Sequence[str]]):
        self._signal_lanes = signal_lanes
        self._red_s: dict[str, float] = {}
        self._last_s = 0.0
        self.longest_s: dict[str, float] = {lane.rsplit("_", 1)[0]: 0.0 for lanes in signal_lanes.values() for lane in lanes}

    def after_step(self, runner, data, signals, rows) -> None:
        self.add_step(data["time"], {junction: signal.state for junction, signal in signals.items()},
                      {lane: values["queue_length_vehicles"] for lane, values in data["lanes"].items()})

    def add_step(self, time_s: float, states: Mapping[str, str], queues: Mapping[str, int]) -> None:
        step_s, self._last_s = time_s - self._last_s, time_s
        for junction, lanes in self._signal_lanes.items():
            green = {lane for lane, character in zip(lanes, states[junction]) if character in "Gg"}
            for lane in set(lanes):
                before = self._red_s.get(lane, 0.0)
                # From the moment the first vehicle stands there until green; yellow counts as red.
                self._red_s[lane] = 0.0 if lane in green or not (before or queues[lane]) else before + step_s
                road = lane.rsplit("_", 1)[0]
                self.longest_s[road] = max(self.longest_s[road], self._red_s[lane])


def trip_statistics(path: Path, roads: Mapping[str, str] | None = None) -> dict[str, Any]:
    """From SUMO's own trip records; broken-down cars (incidents) are not traffic and left out.
    ``roads``: where each vehicle enters, for the figures per road."""
    trips = [t.attrib for t in ET.parse(path).getroot().findall("tripinfo") if not t.get("id").startswith("incident")]
    if not trips:
        raise ValueError(f"{path}: no vehicles")
    outside = [float(t["departDelay"]) for t in trips]
    waits = [float(t["waitingTime"]) + delay for t, delay in zip(trips, outside)]
    by_road: dict[str, list[tuple[float, float]]] = {}
    for trip, delay, wait in zip(trips, outside, waits):
        if roads is not None:
            by_road.setdefault(roads[trip["id"]], []).append((float(trip["timeLoss"]) + delay, wait))
    return {"vehicles": len(trips), "finished": sum(float(t["arrival"]) >= 0 for t in trips),
            "mean_delay_s": sum(float(t["timeLoss"]) for t in trips) / len(trips) + sum(outside) / len(trips),
            "mean_stops": sum(float(t["waitingCount"]) for t in trips) / len(trips),
            "longest_wait_s": max(waits), "long_waits": sum(wait > LONG_WAIT_S for wait in waits),
            "roads": {road: {"vehicles": len(own), "mean_delay_s": sum(delay for delay, _ in own) / len(own),
                             "longest_wait_s": max(wait for _, wait in own), "long_waits": sum(wait > LONG_WAIT_S for _, wait in own)}
                      for road, own in sorted(by_road.items())}}


def run_once(config: Config, check_seeds=require_development, final_test: bool = False) -> dict[str, Any]:
    """Simulate one run and measure it; nothing is kept on disk. ``final_test`` only for the final comparison."""
    check_seeds([config.seed])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        backend = TraCIBackend(directory, tripinfo_output=True, unfinished_trips=True)
        runner = Runner(config, backend, lambda row: None, final_test=final_test)
        try:
            runner.start()
            spillback = SpillbackDetector.from_backend(backend, config.step_length)
            red = RedWatch(backend.signal_lanes)
            full = FullRoads.from_backend(backend, config.step_length)
            runner.after_step = lambda *step: (spillback.after_step(*step), red.after_step(*step), full.after_step(*step))
            while runner.state == "running":
                runner.step()
        finally:
            runner.stop()
        spilled = spillback.document(runner.run_id)
        blocked = [event for event in spilled["events"] if event["upstream_kind"] == "signal"]
        blocked_s = {kind: sum(lane["blocked_s"] for lane in spilled["lanes"] if lane["upstream_kind"] == kind) for kind in ("signal", "entry")}
        said = runner.controller.report() or {}
        return {"controller": config.controller.type, "settings": backend.metadata["controller_settings"], "seed": config.seed,
                "car_following": config.car_following,
                **trip_statistics(Path(directory) / "tripinfo.xml", entry_roads(Path(directory) / "demand.rou.xml")),
                "longest_red_s": max(red.longest_s.values()), "longest_red_by_road_s": dict(sorted(red.longest_s.items())),
                "spillbacks_between_junctions": len(blocked), "green_into_full_road_s": full.green_into_full_s,
                "blocked_between_junctions_s": blocked_s["signal"], "blocked_entries_s": blocked_s["entry"],
                **spread(spilled["events"], feeds(backend.signal_facts)),
                "simulated_s": runner.time, "controller_fallbacks": said.get("fallbacks", 0), "decision_ms": said.get("decision_ms"),
                "teleports": runner.teleports, "collisions": runner.collisions}


def run_all(configs: Iterable[Config], workers: int = 1, report: Callable[[dict], None] = lambda run: None,
            check_seeds=require_development, final_test: bool = False) -> list[dict[str, Any]]:
    """In the order given. All seeds are checked before anything is simulated."""
    configs, runs = list(configs), []
    check_seeds([config.seed for config in configs])
    if workers == 1:
        results = (run_once(config, check_seeds, final_test) for config in configs)
        for run in results:
            report(run)
            runs.append(run)
        return runs
    with ProcessPoolExecutor(workers) as pool:
        for run in pool.map(run_once, configs, [check_seeds] * len(configs), [final_test] * len(configs)):
            report(run)
            runs.append(run)
    return runs


# ---------------------------------------------------------------- summary

def mean_and_interval(values: Sequence[float]) -> tuple[float, float | None]:
    """Mean and half the width of its 95% confidence interval (Student's t); None for one value."""
    n, mean = len(values), sum(values) / len(values)
    if n < 2:
        return mean, None
    deviation = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    return mean, (T95[n - 2] if n - 2 < len(T95) else 1.96) * deviation / math.sqrt(n)


def _by_road(runs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, float]]:
    """Over all runs of one controller. Roads between junctions only have a longest red."""
    result = {road: {"longest_red_s": max(run["longest_red_by_road_s"][road] for run in runs)} for road in runs[0]["longest_red_by_road_s"]}
    for road in sorted({road for run in runs for road in run["roads"]}):
        own = [run["roads"][road] for run in runs if road in run["roads"]]
        vehicles = sum(r["vehicles"] for r in own)
        result.setdefault(road, {}).update(
            mean_delay_s=round(sum(r["mean_delay_s"] * r["vehicles"] for r in own) / vehicles, 1),
            longest_wait_s=max(r["longest_wait_s"] for r in own),
            long_waits_percent=round(100 * sum(r["long_waits"] for r in own) / vehicles, 1))
    return result


def summarize(runs: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row per controller, best first. Differences are between runs with the same seed, so the
    traffic is the same on both sides."""
    by_controller: dict[str, dict[int, Mapping[str, Any]]] = {}
    for run in runs:
        own = by_controller.setdefault(run["controller"], {})
        if run["seed"] in own:
            raise ValueError(f"{run['controller']}: seed {run['seed']} was run twice")
        own[run["seed"]] = run
    all_seeds = {tuple(sorted(own)) for own in by_controller.values()}
    if len(all_seeds) != 1:
        raise ValueError("every controller must run the same seeds")
    for seed in all_seeds.pop():
        if len({own[seed]["vehicles"] for own in by_controller.values()}) != 1:
            raise ValueError(f"seed {seed}: the controllers did not get the same vehicles")
    rows = []
    reference = by_controller.get(REFERENCE)
    for name, own in by_controller.items():
        delay, interval = mean_and_interval([run["mean_delay_s"] for run in own.values()])
        row = {"controller": name, "runs": len(own), "mean_delay_s": round(delay, 2),
               "mean_delay_interval_s": None if interval is None else round(interval, 2),
               "mean_stops": round(sum(run["mean_stops"] for run in own.values()) / len(own), 2),
               "longest_wait_s": max(run["longest_wait_s"] for run in own.values()),
               "long_waits_percent": round(100 * sum(r["long_waits"] for r in own.values()) / sum(r["vehicles"] for r in own.values()), 1),
               "longest_red_s": max(run["longest_red_s"] for run in own.values()), "roads": _by_road(list(own.values())),
               "finished_percent": round(100 * sum(r["finished"] for r in own.values()) / sum(r["vehicles"] for r in own.values()), 1),
               **{f"{key[:-2]}_per_hour_s": round(3600 * sum(r[key] for r in own.values()) / sum(r["simulated_s"] for r in own.values()), 1)
                  for key in ("green_into_full_road_s", "blocked_between_junctions_s", "blocked_entries_s")},
               "longest_chain_roads": max(run["longest_chain_roads"] for run in own.values()),
               **{key: sum(run[key] for run in own.values()) for key in ("spillbacks_between_junctions", "passed_on_spillbacks",
                                                                        "controller_fallbacks", "teleports", "collisions")}}
        if reference is not None and name != REFERENCE:
            change, width = mean_and_interval([run["mean_delay_s"] - reference[seed]["mean_delay_s"] for seed, run in own.items()])
            row["change_to_fixed_time_s"] = round(change, 2)
            row["change_interval_s"] = None if width is None else round(width, 2)
            row["better_than_fixed_time_on_seeds"] = sum(run["mean_delay_s"] < reference[seed]["mean_delay_s"] for seed, run in own.items())
        rows.append(row)
    return sorted(rows, key=lambda row: (row["mean_delay_s"], row["controller"]))


def table(rows: list[Mapping[str, Any]]) -> str:
    lines = [f"{'controller':14}{'delay':>9}{'vs fixed_time (95%)':>24}{'better on':>11}{'longest wait':>14}{'over 5 min':>12}{'longest red':>13}{'finished':>10}"
             f"{'spillbacks':>12}{'full-road green':>17}{'blocked':>10}{'entries blocked':>17}{'passed on':>11}{'chain':>7}"
             f"{'fallbacks':>11}{'collisions':>12}{'teleports':>11}"]
    for row in rows:
        width = row.get("change_interval_s")
        change = "" if "change_to_fixed_time_s" not in row else f"{row['change_to_fixed_time_s']:+.1f} s" + (f" +- {width:.1f}" if width is not None else "")
        better = f"{row['better_than_fixed_time_on_seeds']}/{row['runs']}" if change else ""
        lines.append(f"{row['controller']:14}{row['mean_delay_s']:7.1f} s{change:>24}{better:>11}{row['longest_wait_s']:12.0f} s"
                     f"{row['long_waits_percent']:11.1f}%{row['longest_red_s']:11.0f} s"
                     f"{row['finished_percent']:9.1f}%{row['spillbacks_between_junctions']:12}{row['green_into_full_road_per_hour_s']:15.0f} s"
                     f"{row['blocked_between_junctions_per_hour_s']:8.0f} s{row['blocked_entries_per_hour_s']:15.0f} s"
                     f"{row['passed_on_spillbacks']:11}{row['longest_chain_roads']:7}"
                     f"{row['controller_fallbacks']:11}{row['collisions']:12}{row['teleports']:11}")
    return "\n".join(lines)


def road_table(rows: list[Mapping[str, Any]]) -> str:
    """Per road where vehicles enter: average delay, and in brackets the longest wait."""
    roads = [road for road, values in rows[0]["roads"].items() if "mean_delay_s" in values]
    lines = ["Average delay (longest wait) in s, by the road where vehicles enter",
             f"{'controller':14}" + "".join(f"{road:>14}" for road in roads)]
    for row in rows:
        cells = (f"{row['roads'][road]['mean_delay_s']:.0f} ({row['roads'][road]['longest_wait_s']:.0f})" for road in roads)
        lines.append(f"{row['controller']:14}" + "".join(f"{cell:>14}" for cell in cells))
    return "\n".join(lines)


def document(scenario: str, duration_s: float, runs: list[dict[str, Any]], car_following: str = CAR_FOLLOWING[0]) -> dict[str, Any]:
    return {"format": FORMAT, "scenario_id": scenario, "duration_s": duration_s, "car_following": car_following,
            "seeds": sorted({run["seed"] for run in runs}),
            "note": "actuated decides in every simulation step, the other controllers at every decision interval",
            "summary": summarize(runs), "runs": runs}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_simulation.compare", description="Compare controllers on the same traffic")
    parser.add_argument("--output", type=Path, required=True, help="New directory for comparison.json")
    parser.add_argument("--scenario", choices=available_scenarios(), default="varied")
    parser.add_argument("--controllers", nargs="+", choices=sorted(all_controllers()), default=sorted(all_controllers()))
    parser.add_argument("--seeds", type=int, nargs="+", help=f"Default: the tuning seeds. Only {' and '.join(DEVELOPMENT)} seeds")
    parser.add_argument("--duration", type=float, help="Default: the scenario's own duration")
    parser.add_argument("--car-following", choices=CAR_FOLLOWING, default=CAR_FOLLOWING[0],
                        help="SUMO's driving model for every vehicle (default: %(default)s)")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)
    try:
        chosen = sorted(set(args.seeds or seeds("tuning")))
        require_development(chosen)
        args.output.mkdir(parents=True, exist_ok=False)
        configs = [load_scenario(args.scenario, seed=seed, duration=args.duration, controller_type=name, car_following=args.car_following)
                   for seed in chosen for name in dict.fromkeys(args.controllers)]
        runs = run_all(configs, args.workers, lambda run: print(
            f"{run['seed']} ({split_of(run['seed'])}) {run['controller']}: {run['mean_delay_s']:.1f} s", file=sys.stderr, flush=True))
        result = document(args.scenario, configs[0].duration, runs, args.car_following)
        write_json_atomic(args.output / "comparison.json", result)
    except Exception as exc:
        print(f"Comparison failed: {exc}", file=sys.stderr)
        return 1
    print(table(result["summary"]))
    print()
    print(road_table(result["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
