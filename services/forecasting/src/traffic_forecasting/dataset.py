"""The training dataset of the arrival forecast (decision 0016).

One row per lane and moment (every 5 s): the features known then, and how many vehicles passed
the lane's ``advance`` sensor in each of the next four 15 s blocks.

Only runs with training or tuning seeds are accepted (change 3). The seed is read from the
run's own metadata.json, never from a folder name. Of a run directory, only metadata.json,
detectors.jsonl, signals.jsonl and summary.json are read.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import platform
from typing import Any, Iterator

import numpy as np

from traffic_simulation.rundir import write_json_atomic
from traffic_simulation.seeds import DEVELOPMENT, require_development, split_of
from traffic_simulation.sensors import (
    ADVANCE, STOP, LaneSensors, LaneSignal, SensorReport, detector_validator, signal_validator)

from .features import BLOCK_S, FEATURES, INTERVAL_S, WARM_UP_S, FeatureBuilder

FORMAT = "traffic-ai/forecast-dataset@1"
BLOCKS = 4
HORIZON_S = BLOCKS * BLOCK_S
TARGETS = tuple(f"arrivals_{k * BLOCK_S}_{(k + 1) * BLOCK_S}s" for k in range(BLOCKS))
ARRAYS = ("features", "targets", "run", "seed", "lane", "time_s")


# ---------------------------------------------------------------- reading a run

@dataclass(frozen=True)
class Run:
    run_id: str
    seed: int
    controller: str
    scenario_id: str
    duration_s: float
    sumo_version: str
    teleports: int
    collisions: int
    lane_facts: dict[str, Any]
    # One entry per interval: (end time, sensor reports by lane, signals by lane).
    intervals: list[tuple[float, dict[str, LaneSensors], dict[str, LaneSignal]]]

    @property
    def split(self) -> str:
        return split_of(self.seed)


def _rows(path: Path, run_id: str, validate) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, start=1):
            row = json.loads(line)
            try:
                validate(row)
            except Exception as exc:
                raise ValueError(f"{path}:{number}: {getattr(exc, 'message', exc)}") from exc
            if row["run_id"] != run_id:
                raise ValueError(f"{path}:{number}: belongs to run {row['run_id']}, not {run_id}")
            yield row


def read_run(directory: Path, check_seeds=require_development) -> Run:
    """Read and check one completed run; refuses test seeds before reading any measurement.

    Only the final test (``traffic_forecasting.final_test``) passes another ``check_seeds``."""
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    config, run_id = metadata["config"], metadata["run_id"]
    check_seeds([config["seed"]])
    if "lanes" not in metadata:
        raise ValueError(f"{directory}: metadata.json has no road facts; the run is from before step 18")
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    if summary["status"] != "completed" or summary["run_id"] != run_id:
        raise ValueError(f"{directory}: not a completed run")

    lanes = set(metadata["lanes"])
    reports: dict[float, dict[str, dict[str, SensorReport]]] = {}
    for row in _rows(directory / "detectors.jsonl", run_id, detector_validator()):
        if row["interval_s"] != INTERVAL_S:
            raise ValueError(f"{directory}: sensors report every {row['interval_s']:g} s; only {INTERVAL_S} s is supported")
        lane = reports.setdefault(row["simulation_time_s"], {}).setdefault(row["lane_id"], {})
        if row["position"] in lane:
            raise ValueError(f"{directory}: {row['detector_id']} reported twice at {row['simulation_time_s']:g} s")
        lane[row["position"]] = SensorReport(row["vehicle_count"], row["occupancy_percent"], row["mean_speed_mps"])
    signals: dict[float, dict[str, LaneSignal]] = {}
    for row in _rows(directory / "signals.jsonl", run_id, signal_validator()):
        at = signals.setdefault(row["simulation_time_s"], {})
        if row["lane_id"] in at:
            raise ValueError(f"{directory}: two signals for {row['lane_id']} at {row['simulation_time_s']:g} s")
        at[row["lane_id"]] = LaneSignal(row["signal"], row["time_in_signal_s"])

    times = [INTERVAL_S * (k + 1) for k in range(int(config["duration"] // INTERVAL_S))]
    if sorted(reports) != times or sorted(signals) != times:
        raise ValueError(f"{directory}: sensor reports or signals are missing for some intervals")
    intervals = []
    for time in times:
        complete = set(reports[time]) == lanes == set(signals[time]) and all(
            set(positions) == {STOP, ADVANCE} for positions in reports[time].values())
        if not complete:
            raise ValueError(f"{directory}: some lanes have no sensor report or signal at {time} s")
        intervals.append((time, {lane: LaneSensors(p[STOP], p[ADVANCE]) for lane, p in reports[time].items()}, signals[time]))
    version = metadata["sumo_version"]
    return Run(run_id, config["seed"], config["controller"]["type"], config["scenario_id"], config["duration"],
               str(version[-1] if isinstance(version, (list, tuple)) else version),
               summary["teleports_started"], summary["colliding_vehicles"], metadata["lanes"], intervals)


# ---------------------------------------------------------------- rows

def run_features(run: Run) -> tuple[np.ndarray, np.ndarray]:
    """(issue times, features as time x lane x feature); fed forward in time only."""
    builder, times, rows = FeatureBuilder(run.lane_facts), [], []
    for time, sensors, signals in run.intervals:
        builder.add(time, sensors, signals)
        if builder.ready:
            times.append(time)
            rows.append(builder.features())
    return np.array(times), np.array(rows).reshape(len(times), len(builder.lanes), len(FEATURES))


def run_targets(run: Run, times: np.ndarray) -> np.ndarray:
    """Arrivals in the blocks after each time, as time x lane x block. The only code that looks ahead."""
    lanes = sorted(run.lane_facts)
    arrived = np.zeros((len(run.intervals) + 1, len(lanes)), dtype=np.int64)
    for k, (_, sensors, _) in enumerate(run.intervals):
        arrived[k + 1] = arrived[k] + [sensors[lane].advance.vehicle_count for lane in lanes]
    now, step = np.round(times / INTERVAL_S).astype(int), BLOCK_S // INTERVAL_S
    return np.stack([arrived[now + (k + 1) * step] - arrived[now + k * step] for k in range(BLOCKS)], axis=-1)


def run_arrays(run: Run) -> dict[str, np.ndarray]:
    """The rows of one run, by time and then lane; without the last minute, whose future is unknown."""
    if run.duration_s < WARM_UP_S + HORIZON_S:
        raise ValueError(f"run {run.run_id}: {run.duration_s:g} s is too short for a forecast")
    times, features = run_features(run)
    keep = times + HORIZON_S <= run.intervals[-1][0]
    times, features = times[keep], features[keep]
    targets, lanes = run_targets(run, times), features.shape[1]
    return {
        "features": features.reshape(-1, len(FEATURES)).astype(np.float32),
        "targets": targets.reshape(-1, BLOCKS).astype(np.int16),
        "seed": np.full(len(times) * lanes, run.seed, dtype=np.int32),
        "lane": np.tile(np.arange(lanes, dtype=np.int16), len(times)),
        "time_s": np.repeat(times, lanes).astype(np.int32),
    }


# ---------------------------------------------------------------- the dataset

@dataclass(frozen=True)
class Dataset:
    arrays: dict[str, np.ndarray]
    document: dict[str, Any]        # dataset.json

    def rows(self, split: str) -> np.ndarray:
        """Which rows belong to ``train`` or ``tuning``."""
        if split not in DEVELOPMENT:
            raise ValueError(f"a dataset holds only {' and '.join(DEVELOPMENT)} rows, not {split!r}")
        members = [seed for seed in np.unique(self.arrays["seed"]).tolist() if split_of(seed) == split]
        return np.isin(self.arrays["seed"], members)


def data_hash(arrays: dict[str, np.ndarray]) -> str:
    """Of the values, so it does not depend on how the file was compressed."""
    digest = hashlib.sha256()
    for name in ARRAYS:
        array = np.ascontiguousarray(arrays[name])
        array = array.astype(array.dtype.newbyteorder("<"))
        digest.update(f"{name}:{array.dtype.str}:{array.shape};".encode())
        digest.update(array.tobytes())
    return digest.hexdigest()


def _job(directory: Path) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    run = read_run(directory)
    arrays = run_arrays(run)
    return {"run_id": run.run_id, "seed": run.seed, "split": run.split, "controller_type": run.controller,
            "scenario_id": run.scenario_id, "duration_s": run.duration_s, "sumo_version": run.sumo_version,
            "teleports": run.teleports, "colliding_vehicles": run.collisions,
            "lanes": sorted(run.lane_facts), "rows": len(arrays["seed"])}, arrays


def build(directories, workers: int = 1) -> Dataset:
    """From run directories, in any order: rows are sorted by seed and then controller."""
    directories = list(directories)
    if not directories:
        raise ValueError("no runs to build a dataset from")
    if workers == 1:
        results = [_job(directory) for directory in directories]
    else:
        with ProcessPoolExecutor(workers) as pool:
            results = list(pool.map(_job, directories))
    results.sort(key=lambda result: (result[0]["seed"], result[0]["controller_type"], result[0]["run_id"]))
    runs = [run for run, _ in results]
    if len({run["run_id"] for run in runs}) != len(runs):
        raise ValueError("the same run was given twice")
    # Runs may come from several networks (decision 0024): ``lane`` is then the place of the lane's id among
    # the ids of all of them, which with the run says which lane it is. With one network nothing changes.
    lanes = sorted({lane for run in runs for lane in run["lanes"]})
    place = {lane: i for i, lane in enumerate(lanes)}
    for run, part in results:
        part["lane"] = np.array([place[lane] for lane in run["lanes"]], dtype=np.int16)[part["lane"]]
    arrays = {name: np.concatenate([part[name] for _, part in results]) for name in ARRAYS if name != "run"}
    arrays["run"] = np.repeat(np.arange(len(runs), dtype=np.int16), [run["rows"] for run in runs])
    seeds = sorted({run["seed"] for run in runs})
    return Dataset(arrays, {
        "format": FORMAT, "data_sha256": data_hash(arrays), "rows": len(arrays["seed"]),
        "seeds": {split: [seed for seed in seeds if split_of(seed) == split] for split in DEVELOPMENT},
        "features": list(FEATURES), "targets": list(TARGETS), "lanes": lanes,
        "interval_s": INTERVAL_S, "block_s": BLOCK_S, "horizon_s": HORIZON_S, "warm_up_s": WARM_UP_S,
        "software": {"python": platform.python_version(), "numpy": np.__version__,
                     "sumo": sorted({run["sumo_version"] for run in runs})},
        "runs": [{key: value for key, value in run.items() if key not in ("lanes", "sumo_version")} for run in runs],
    })


def save(dataset: Dataset, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    np.savez_compressed(directory / "dataset.npz", **dataset.arrays)
    write_json_atomic(directory / "dataset.json", dataset.document)


def load(directory: Path) -> Dataset:
    """Refuses a changed file, another format, and any row whose seed is not for training or tuning."""
    document = json.loads((directory / "dataset.json").read_text(encoding="utf-8"))
    if document["format"] != FORMAT or document["features"] != list(FEATURES) or document["targets"] != list(TARGETS):
        raise ValueError(f"{directory}: made by another version; build it again")
    with np.load(directory / "dataset.npz", allow_pickle=False) as file:
        arrays = {name: file[name] for name in ARRAYS}
    if data_hash(arrays) != document["data_sha256"]:
        raise ValueError(f"{directory}: dataset.npz does not match dataset.json")
    require_development(np.unique(arrays["seed"]).tolist())
    return Dataset(arrays, document)
