"""Fit the queueing model on training seeds and check it against SUMO on tuning seeds (change 4).

    python -m traffic_simulation.collect --exact --seeds <1001-1010 and 2001-2010> --output artifacts/queue-runs
    python -m traffic_optimization.check --runs artifacts/queue-runs --output artifacts/queue-check --fit

Without ``--fit`` it scores the committed parameters. This is the only code of this module that reads
true vehicle numbers (updates.jsonl, full_roads.json): offline, to measure the model. Test seeds are refused.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Sequence

import numpy as np

from traffic_forecasting.dataset import read_run
from traffic_forecasting.features import FeatureBuilder
from traffic_forecasting.model import DEFAULT_VERSION as ARRIVAL_MODEL, HORIZONS_S as FORECAST_HORIZONS_S, ArrivalModel, load as load_arrival_model
from traffic_simulation.fullroads import FORMAT as FULL_ROADS_FORMAT
from traffic_simulation.rundir import write_json_atomic
from traffic_simulation.seeds import require_development, require_training, split_of
from traffic_simulation.sensors import QueueEstimator

from .queueing import (
    PARAMETERS_FILE, PARAMETERS_FORMAT, Network, Parameters, QueueModel, discharge, load_parameters, per_second)
from .tracking import RateSettings, RoadTracker, load_rate_settings, yielding_lanes

INTERVAL_S = 5
AHEAD_S = (15, 30, 45, 60, 90)
WARM_UP_S = 120
CONGESTED = 8                       # standing cars at the start, the dashboard's yellow level (decision 0011)
LATE_RED_S = 10                     # the queue has settled
# What a textbook would assume: 1,900 cars per hour of green for every lane, 2 s start delay.
TEXTBOOK = Parameters(drive_speed_mps=13.89, start_delay_s=2, priority_rate=1900 / 3600, yielding_rate=1900 / 3600, yellow_rate=0.0)


# ---------------------------------------------------------------- a run with its true values

@dataclass(frozen=True)
class ExactRun:
    name: str
    seed: int
    controller: str
    network: Network
    yielding: dict[str, bool]
    vehicles: np.ndarray                # true, second x lane (in the order of network.lanes); row 0 is empty
    queue: np.ndarray                   # true: standing cars
    states: dict[str, list[str]]        # intersection -> signal state in every second; index 0 is second 1
    arrivals: np.ndarray                # cars per second at the advance sensor, second x lane; row 0 is second 1
    intervals: list                     # per interval: (sensor reports, lane signals, queue estimates)
    forecasts: dict[int, dict[str, list[float]]]     # time -> lane -> expected arrivals per second
    cars_when_full: dict[str, list[int]]                # lane -> cars on it whenever it became full

    @property
    def seconds(self) -> int:
        return len(self.vehicles) - 1


def read_exact(directory: Path, forecaster: ArrivalModel | None = None, check_seeds=require_development) -> ExactRun:
    """A run made with ``traffic_simulation.collect --exact``."""
    run = read_run(directory, check_seeds)                  # refuses seeds before reading any measurement
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    network = Network.from_metadata(metadata)
    lanes, seconds = list(network.lanes), round(run.duration_s)
    vehicles, queue = np.zeros((seconds + 1, len(lanes))), np.zeros((seconds + 1, len(lanes)))
    states: dict[str, list[str]] = {junction: [] for junction in network.intersections}
    with (directory / "updates.jsonl").open(encoding="utf-8") as lines:
        for second, line in enumerate(lines, start=1):
            update = json.loads(line)
            if update["run_id"] != run.run_id or update["simulation_time_s"] != second:
                raise ValueError(f"{directory}: updates.jsonl must have one row per second of this run")
            values = {lane["lane_id"]: lane for lane in update["lanes"]}
            vehicles[second] = [values[lane]["vehicle_count"] for lane in lanes]
            queue[second] = [values[lane]["queue_length_vehicles"] for lane in lanes]
            for intersection in update["intersections"]:
                states[intersection["intersection_id"]].append(intersection["signal_state"])
    if any(len(s) != seconds for s in states.values()):
        raise ValueError(f"{directory}: updates.jsonl is incomplete")
    full_roads = json.loads((directory / "full_roads.json").read_text(encoding="utf-8"))
    if full_roads["format"] != FULL_ROADS_FORMAT or set(full_roads["cars_when_full"]) != set(lanes):
        raise ValueError(f"{directory}: full_roads.json is from another version or another network")

    builder, estimators = FeatureBuilder(run.lane_facts), {lane: QueueEstimator(network.lanes[lane].distance_m) for lane in lanes}
    arrivals, intervals, forecasts = [], [], {}
    for time_s, sensors, signals in run.intervals:
        arrivals += [[sensors[lane].advance.vehicle_count / INTERVAL_S for lane in lanes]] * INTERVAL_S
        estimates = {lane: e.update(time_s, INTERVAL_S, sensors[lane], signals[lane].signal == "green") for lane, e in estimators.items()}
        intervals.append((sensors, signals, estimates))
        builder.add(time_s, sensors, signals)
        if forecaster is not None and builder.ready:
            expected = forecaster.predict(builder.features()).expected
            forecasts[round(time_s)] = {lane: per_second(expected[i], FORECAST_HORIZONS_S) for i, lane in enumerate(builder.lanes)}
    return ExactRun(directory.name, run.seed, run.controller, network, yielding_lanes(network, metadata["signals"]),
                    vehicles, queue, states, np.array(arrivals), intervals, forecasts, full_roads["cars_when_full"])


# ---------------------------------------------------------------- predicting a recorded run

# What the model is given. ``alone`` measures the model itself; ``in_use`` is what an optimizer gets.
VARIANTS = ("alone", "fixed_rates", "textbook", "linked", "in_use")


def predict_run(run: ExactRun, parameters: Parameters, settings: RateSettings = RateSettings(), variant: str = "alone",
                every_s: int = 15, ahead_s: Sequence[int] = AHEAD_S) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(start times, cars, waiting); the last two as start x time ahead x lane."""
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}")
    if variant == "in_use":
        ahead_s = [s for s in ahead_s if s <= FORECAST_HORIZONS_S[-1]]
    model, lanes, longest = QueueModel(run.network, parameters), list(run.network.lanes), max(ahead_s)
    tracker = RoadTracker(run.network, run.yielding, parameters, settings)
    entries = [lane for lane in lanes if not run.network.feeders(lane)]
    starts, cars, waiting = [], [], []
    for k, (sensors, signals, estimates) in enumerate(run.intervals, start=1):
        now = k * INTERVAL_S
        tracker.add(INTERVAL_S, sensors, signals, estimates)
        if now < WARM_UP_S or now % every_s or now + max(AHEAD_S) > run.seconds:
            continue
        start = tracker.start()
        if variant == "in_use":
            arrivals = run.forecasts[now]
        else:
            real = run.arrivals[now:now + longest]
            arrivals = {lane: real[:, i].tolist() for i, lane in enumerate(lanes) if variant != "linked" or lane in entries}
            start = {lane: replace(start[lane], vehicles=float(run.vehicles[now, i]), queue=float(run.queue[now, i]),
                                   rate=start[lane].rate if variant in ("alone", "linked") else None)
                     for i, lane in enumerate(lanes)}
        plan = {junction: [(state, 1) for state in states[now:now + longest]] for junction, states in run.states.items()}
        prediction = model.predict(start, plan, arrivals, longest).lanes
        starts.append(now)
        # Cars that did not fit on the road have passed its sensor, so in SUMO they are on it.
        cars.append([[prediction[lane].vehicles[s] + prediction[lane].outside[s] for lane in lanes] for s in ahead_s])
        waiting.append([[prediction[lane].waiting[s] + prediction[lane].outside[s] for lane in lanes] for s in ahead_s])
    return np.array(starts), np.array(cars), np.array(waiting)


# ---------------------------------------------------------------- scores

def _score(errors: np.ndarray) -> dict[str, float] | None:
    return {"n": int(errors.size), "mae": round(float(np.abs(errors).mean()), 3), "bias": round(float(errors.mean()), 3)} if errors.size else None


def _job(job) -> dict[str, Any]:
    run, parameters, settings = job
    lanes = list(run.network.lanes)
    result: dict[str, Any] = {"name": run.name, "seed": run.seed, "controller": run.controller, "lanes": lanes,
                              "yielding": [run.yielding[lane] for lane in lanes],
                              "linked": [bool(run.network.feeders(lane)) for lane in lanes], "cars": {}, "waiting": {}}
    for variant in VARIANTS:
        starts, cars, waiting = predict_run(run, TEXTBOOK if variant == "textbook" else parameters, settings, variant)
        ahead = np.array(AHEAD_S[:cars.shape[1]])
        then = starts[:, None] + ahead[None, :]
        result["cars"][variant] = cars - run.vehicles[then]
        result["waiting"][variant] = waiting - run.queue[then]
    result["cars"]["nothing_changes"] = run.vehicles[starts][:, None, :] - run.vehicles[starts[:, None] + np.array(AHEAD_S)]
    result["waiting"]["nothing_changes"] = run.queue[starts][:, None, :] - run.queue[starts[:, None] + np.array(AHEAD_S)]
    result["congested"] = run.queue[starts] >= CONGESTED
    # Red for a while at the moment that is predicted, as start x ahead x lane.
    red = _red(run, lanes)
    then = starts[:, None] + np.array(AHEAD_S)
    result["late_red"] = np.stack([red[then - s] for s in range(LATE_RED_S + 1)]).all(axis=0)
    return result


def _red(run: ExactRun, lanes: list[str]) -> np.ndarray:
    """Second x lane: is the whole lane red? Row 0 is the moment before second 1."""
    columns = []
    for lane in lanes:
        item = run.network.lanes[lane]
        columns.append([False] + [all(state[m.signal] in "rR" for m in item.movements) for state in run.states[item.intersection_id]])
    return np.array(columns).T


def scores(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Errors in cars, positive when the model expects too many."""
    lanes = results[0]["lanes"]
    everything = np.ones(len(lanes), dtype=bool)
    yielding, linked = np.array(results[0]["yielding"]), np.array(results[0]["linked"])

    def collect(measure: str, variant: str, k: int, congested: bool, columns=everything, controller=None, late_red=False):
        parts = []
        for r in results:
            if controller in (None, r["controller"]):
                chosen = np.broadcast_to(columns, r["congested"].shape) & (r["congested"] | (not congested))
                if late_red:
                    chosen = chosen & r["late_red"][:, k]
                parts.append(r[measure][variant][:, k][chosen])
        return _score(np.concatenate(parts))

    def ahead(measure: str, variant: str, **other):
        count = results[0][measure][variant].shape[1]
        return {str(s): collect(measure, variant, k, **other) for k, s in enumerate(AHEAD_S[:count])}

    variants = ("nothing_changes",) + VARIANTS
    document: dict[str, Any] = {"seeds": sorted({r["seed"] for r in results}), "runs": len(results), "congested_from_queue": CONGESTED}
    for title, congested in (("all", False), ("congested", True)):
        document[title] = {
            "cars": {v: ahead("cars", v, congested=congested) for v in variants},
            "cars_yielding_lanes": {v: ahead("cars", v, congested=congested, columns=yielding) for v in variants},
            "cars_other_lanes": {v: ahead("cars", v, congested=congested, columns=~yielding) for v in variants},
            "cars_between_junctions": {v: ahead("cars", v, congested=congested, columns=linked) for v in variants},
            **{f"cars_{c}": {v: ahead("cars", v, congested=congested, controller=c) for v in variants}
               for c in sorted({r["controller"] for r in results})},
            "standing_queue": {v: ahead("waiting", v, congested=congested) for v in variants},
            "standing_queue_late_in_red": {v: ahead("waiting", v, congested=congested, late_red=True) for v in variants},
        }
        document[title]["cars_per_lane"] = {lane: {v: ahead("cars", v, congested=congested, columns=np.arange(len(lanes)) == i)
                                                   for v in ("nothing_changes", "alone", "in_use")} for i, lane in enumerate(lanes)}
    return document


def table(document: dict[str, Any]) -> str:
    lines = []
    for title in ("all", "congested"):
        for measure, values in document[title].items():
            if measure == "cars_per_lane":
                continue
            lines.append(f"\n{title}: {measure}  (mean absolute error, bias)")
            for variant, by_time in values.items():
                lines.append(f"  {variant:16}" + "".join(f"{s + ' s':>6} {x['mae']:5.2f} {x['bias']:+6.2f}" if x else f"{s + ' s':>6}      -      "
                                                        for s, x in by_time.items()))
    return "\n".join(lines)


# ---------------------------------------------------------------- fitting

GRID: dict[str, Sequence[float]] = {
    "drive_speed_mps": (9.0, 10.0, 11.0, 12.0, 13.0, 14.0),
    "priority_rate": (0.34, 0.36, 0.38, 0.40, 0.42, 0.44, 0.46), "yielding_rate": (0.13, 0.15, 0.17, 0.19, 0.21, 0.23),
    "yellow_rate": (0.0, 0.1, 0.2, 0.3, 0.4, 0.5)}
CROSSING = (1, 2, 3, 4, 5, 6, 7, 8)
RATE_GRID: dict[str, Sequence[float]] = {
    "min_vehicles": (4, 8, 12, 16), "trust_after_s": (10.0, 20.0, 40.0, 80.0), "fade_s": (300.0, 600.0, 1200.0)}
# How a green begins is measured directly (decision 0021): errors in the number of cars on the road hardly
# show it, but an optimizer that expects too much of it switches too often.
START_DELAYS, HEAD_STARTS = (0, 1, 2, 3), (0.0, 0.25, 0.5, 0.75, 1.0)
LONG_QUEUE = 12                     # standing cars at the start of green: more than 30 s of green let through
START_MARKS_S = (5, 10, 15, 20, 25, 30)
_runs: list[ExactRun] = []          # in a worker process: the runs to fit on


def _keep(runs: list[ExactRun]) -> None:
    _runs[:] = runs


def _loss_job(job) -> tuple[float, float]:
    """(sum of weighted errors, sum of weights) of one run; congested lanes count twice."""
    index, parameters, settings, variant = job
    run, ahead = _runs[index], (30, 60, 90)
    starts, cars, _ = predict_run(run, parameters, settings, variant, every_s=45, ahead_s=ahead)
    errors = np.abs(cars - run.vehicles[starts[:, None] + np.array(ahead)])
    weights = np.broadcast_to(1.0 + (run.queue[starts] >= CONGESTED)[:, None, :], errors.shape)
    if variant == "linked":
        columns = [i for i, lane in enumerate(run.network.lanes) if run.network.feeders(lane)]
        errors, weights = errors[:, :, columns], weights[:, :, columns]
    return float((errors * weights).sum()), float(weights.sum())


def cars_by_second_of_green(runs: Sequence[ExactRun]) -> dict[tuple[str, str], dict[int, list[int]]]:
    """(lane, its signal state) -> seconds of green -> cars that had left by then, one number per green
    that began with a long queue."""
    found: dict[tuple[str, str], dict[int, list[int]]] = {}
    for run in runs:
        for i, (name, lane) in enumerate(run.network.lanes.items()):
            left, seconds = 0, 0            # since this green began; 0 seconds: not a green to be counted
            for k, (sensors, signals, _) in enumerate(run.intervals):
                signal = signals[name]
                if signal.signal != "green":
                    seconds = 0
                    continue
                if signal.time_in_signal_s == INTERVAL_S and run.queue[k * INTERVAL_S, i] >= LONG_QUEUE:
                    left, seconds = 0, INTERVAL_S
                elif seconds:
                    seconds += INTERVAL_S
                if seconds:
                    left += sensors[name].stop.vehicle_count
                    if seconds in START_MARKS_S:
                        state = run.states[lane.intersection_id][k * INTERVAL_S]
                        found.setdefault((name, state), {}).setdefault(seconds, []).append(left)
    return found


def measure_start(runs: Sequence[ExactRun], parameters: Parameters) -> Parameters:
    """The start delay from lanes with priority, then the head start from lanes with cars that give way."""
    found, network = cars_by_second_of_green(runs), runs[0].network

    def error(candidate: Parameters, yielding: bool) -> float:
        total = count = 0.0
        for (name, state), marks in found.items():
            if runs[0].yielding[name] == yielding:
                expected = np.cumsum(discharge(network.lanes[name], state, START_MARKS_S[-1], candidate))
                for seconds, cars in marks.items():
                    total += len(cars) * abs(sum(cars) / len(cars) - expected[seconds - 1])
                    count += len(cars)
        return total / count if count else 0.0

    tried = [replace(parameters, start_delay_s=v) for v in START_DELAYS]
    parameters = min(tried, key=lambda p: error(p, False))
    return min((replace(parameters, head_start=v) for v in HEAD_STARTS), key=lambda p: error(p, True))


def blocking_spacing(runs: Sequence[ExactRun]) -> float:
    """Road per car on a road between junctions at the moment its queue reaches its start (decision 0022):
    the average over all such moments, to 0.1 m."""
    network = runs[0].network
    spacings = [network.lanes[lane].length_m / cars for run in runs for lane, counts in run.cars_when_full.items()
                if network.feeders(lane) for cars in counts if cars > 0]
    if not spacings:
        raise ValueError("no road between junctions was ever full")
    return round(float(np.mean(spacings)), 1)


def fit(runs: list[ExactRun], workers: int = 1, report: Callable[[str], None] = lambda line: None) -> tuple[Parameters, RateSettings]:
    """One value at a time, twice through the list, always keeping the best. Only training seeds."""
    if not runs:
        raise ValueError("no runs to fit on")
    require_training([run.seed for run in runs])
    blocking = blocking_spacing(runs)
    report(f"blocking_spacing_m = {blocking}")
    with ProcessPoolExecutor(workers, initializer=_keep, initargs=(runs,)) as pool:
        def loss(parameters: Parameters, settings: RateSettings, variant: str) -> float:
            parts = list(pool.map(_loss_job, [(i, parameters, settings, variant) for i in range(len(runs))]))
            return sum(error for error, _ in parts) / sum(weight for _, weight in parts)

        parameters, settings = Parameters(blocking_spacing_m=blocking), RateSettings()
        for _ in range(2):
            for name, values in GRID.items():       # starting values: without what a run teaches later
                best = min(((loss(replace(parameters, **{name: v}), settings, "fixed_rates"), v) for v in values))
                parameters = replace(parameters, **{name: best[1]})
                report(f"{name} = {best[1]} ({best[0]:.4f})")
            parameters = measure_start(runs, parameters)
            report(f"start_delay_s = {parameters.start_delay_s}, head_start = {parameters.head_start}")
        for _ in range(2):
            for name, values in RATE_GRID.items():
                best = min(((loss(parameters, replace(settings, **{name: v}), "alone"), v) for v in values))
                settings = replace(settings, **{name: best[1]})
                report(f"{name} = {best[1]} ({best[0]:.4f})")
        best = min((loss(replace(parameters, crossing_s=v), settings, "linked"), v) for v in CROSSING)
        report(f"crossing_s = {best[1]} ({best[0]:.4f})")
    return replace(parameters, crossing_s=best[1]), settings


# ---------------------------------------------------------------- command

def _read_job(job) -> ExactRun:
    directory, with_forecasts = job
    return read_exact(directory, load_arrival_model() if with_forecasts else None)


def read_all(directories: Sequence[Path], with_forecasts: bool, workers: int = 1) -> list[ExactRun]:
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_read_job, [(directory, with_forecasts) for directory in directories]))


def check(directories: Sequence[Path], fit_first: bool, workers: int = 1, report=lambda line: None) -> dict[str, Any]:
    """The document that is saved as parameters.json."""
    by_split: dict[str, list[Path]] = {"train": [], "tuning": []}
    for directory in directories:
        seed = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))["config"]["seed"]
        require_development([seed])
        by_split[split_of(seed)].append(directory)
    if not by_split["tuning"] or (fit_first and not by_split["train"]):
        raise ValueError("needs runs with tuning seeds, and with training seeds to fit")
    if fit_first:
        train = read_all(by_split["train"], False, workers)
        parameters, settings = fit(train, workers, report)
        fitted_on = sorted({run.seed for run in train})
    else:
        parameters, settings = load_parameters(), load_rate_settings()
        fitted_on = json.loads(PARAMETERS_FILE.read_text(encoding="utf-8"))["fitted_on_seeds"]
    runs = read_all(by_split["tuning"], True, workers)
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(_job, [(run, parameters, settings) for run in runs]))
    return {"format": PARAMETERS_FORMAT, "parameters": asdict(parameters), "rates": asdict(settings), "fitted_on_seeds": fitted_on,
            "forecasts": ARRIVAL_MODEL, "tuning_scores": scores(results)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m traffic_optimization.check",
                                     description="Check the queueing model against SUMO, on tuning seeds")
    parser.add_argument("--runs", type=Path, required=True, help="Made with python -m traffic_simulation.collect --exact")
    parser.add_argument("--output", type=Path, required=True, help="New directory for parameters.json")
    parser.add_argument("--fit", action="store_true", help="First fit the parameters on the training seeds")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)
    try:
        args.output.mkdir(parents=True, exist_ok=False)
        document = check(sorted(d for d in args.runs.iterdir() if d.is_dir()), args.fit, args.workers,
                         lambda line: print(line, file=sys.stderr, flush=True))
        write_json_atomic(args.output / "parameters.json", document)
    except Exception as exc:
        print(f"Check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(document["parameters"] | document["rates"]))
    print(table(document["tuning_scores"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
