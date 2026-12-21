"""Forecasting features and dataset (decision 0016, plan step 18)."""
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid5

import numpy as np

from traffic_forecasting.dataset import (
    BLOCKS, HORIZON_S, TARGETS, build, data_hash, load, read_run, run_arrays, run_features, run_targets, save)
from traffic_forecasting.features import FEATURES, WARM_UP_S, FeatureBuilder
from traffic_simulation.seeds import HeldOutSeedError, seeds
from traffic_simulation.sensors import LaneSensors, LaneSignal, SensorReport

FACTS = {
    "J1_J2_0": {"intersection_id": "J2", "length_m": 285.6, "fed_by": [
        {"lane_id": "N1_J1_0", "movement": "left"}, {"lane_id": "S1_J1_0", "movement": "right"},
        {"lane_id": "W_J1_0", "movement": "straight"}]},
    **{lane: {"intersection_id": "J1", "length_m": 242.8, "fed_by": []} for lane in ("N1_J1_0", "S1_J1_0", "W_J1_0")},
}
LANES = sorted(FACTS)               # J1_J2_0, N1_J1_0, S1_J1_0, W_J1_0


def write_run(directory: Path, seed=1001, duration=180, controller="fixed_time", facts=FACTS, noise=0):
    """A synthetic run directory, made only of the files forecasting may read."""
    rng = random.Random(f"{seed}:{controller}:{noise}")
    run_id = str(uuid5(NAMESPACE_URL, f"test:{seed}:{controller}:{noise}"))
    directory.mkdir(parents=True)
    detectors, signals = [], []
    for time in range(5, duration + 1, 5):
        for lane, fact in facts.items():
            for position in ("stop", "advance"):
                count = rng.choice([0, 0, 1, 1, 2, 3])
                detectors.append({
                    "schema_version": "1.0.0", "run_id": run_id, "detector_id": f"{lane}:{position}", "lane_id": lane,
                    "intersection_id": fact["intersection_id"], "position": position, "simulation_time_s": time,
                    "interval_s": 5, "vehicle_count": count, "occupancy_percent": rng.uniform(0, 100),
                    "mean_speed_mps": rng.uniform(1, 14) if count else None})
            phase = time % 70
            green = phase < 30 if lane.startswith(("W_", "J1_")) else 35 <= phase < 65
            signals.append({"schema_version": "1.0.0", "run_id": run_id, "lane_id": lane,
                            "intersection_id": fact["intersection_id"], "simulation_time_s": time,
                            "signal": "green" if green else "red", "time_in_signal_s": min(time, phase % 35)})
    metadata = {"run_id": run_id, "sumo_version": [22, "SUMO test"], "lanes": facts, "config": {
        "seed": seed, "duration": duration, "scenario_id": "varied", "controller": {"type": controller}}}
    summary = {"run_id": run_id, "status": "completed", "teleports_started": 0, "colliding_vehicles": 0}
    write_lines(directory / "detectors.jsonl", detectors)
    write_lines(directory / "signals.jsonl", signals)
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (directory / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return directory


def write_lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class Temporary(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)


# ---------------------------------------------------------------- features

class FeaturesByHand(unittest.TestCase):
    def feed(self, seconds, arrived=lambda lane, k: 0, left=lambda lane, k: 0, signal=lambda lane, k: ("red", 5.0 * k)):
        """``k`` counts intervals from 1."""
        builder = FeatureBuilder(FACTS)
        for k in range(1, seconds // 5 + 1):
            def report(count, occupancy):
                return SensorReport(count, occupancy, 10.0 if count else None)
            builder.add(5 * k, {lane: LaneSensors(report(left(lane, k), 20.0), report(arrived(lane, k), 30.0)) for lane in LANES},
                        {lane: LaneSignal(*signal(lane, k)) for lane in LANES})
        rows = builder.features()
        self.assertEqual(rows.shape, (4, len(FEATURES)))
        return {lane: dict(zip(FEATURES, row)) for lane, row in zip(LANES, rows.tolist())}

    def test_counts_and_lags(self):
        # W_J1_0: k vehicles in interval k. After 300 s (k = 1..60):
        rows = self.feed(300, arrived=lambda lane, k: k if lane == "W_J1_0" else 0)
        w = rows["W_J1_0"]
        self.assertEqual(w["arrivals_15s_lag1"], 58 + 59 + 60)
        self.assertEqual(w["arrivals_15s_lag2"], 55 + 56 + 57)
        self.assertEqual(w["arrivals_15s_lag8"], 37 + 38 + 39)
        self.assertEqual(w["arrivals_60s"], sum(range(49, 61)))
        self.assertEqual(w["arrivals_180s"], sum(range(25, 61)))
        self.assertEqual(w["arrivals_300s"], sum(range(1, 61)))
        self.assertEqual((w["advance_occupancy_percent"], w["stop_occupancy_percent"], w["advance_speed_mps"]), (30, 20, 10))
        self.assertTrue(np.isnan(rows["N1_J1_0"]["advance_speed_mps"]))          # nobody passed
        self.assertEqual((w["is_entry"], w["length_m"]), (1, 242.8))

    def test_history_older_than_five_minutes_is_forgotten(self):
        rows = self.feed(400, arrived=lambda lane, k: 1 if k > 20 else 100)
        self.assertEqual(rows["W_J1_0"]["arrivals_300s"], 60)
        rows = self.feed(1000, arrived=lambda lane, k: k)
        self.assertEqual(rows["W_J1_0"]["arrivals_300s"], sum(range(141, 201)))

    def test_totals_are_scaled_up_early_in_a_run(self):
        rows = self.feed(90, arrived=lambda lane, k: 1)
        w = rows["W_J1_0"]
        self.assertEqual((w["arrivals_60s"], w["arrivals_180s"], w["arrivals_300s"]), (12, 36, 60))
        self.assertEqual(w["arrivals_15s_lag6"], 3)
        self.assertTrue(np.isnan(w["arrivals_15s_lag7"]))                        # 90-105 s ago: before the run

    def test_feeding_lanes(self):
        arrived = {"W_J1_0": 1, "N1_J1_0": 2, "S1_J1_0": 3, "J1_J2_0": 0}
        left = {"W_J1_0": 1, "N1_J1_0": 1, "S1_J1_0": 2, "J1_J2_0": 0}
        signal = {"W_J1_0": ("green", 20.0), "N1_J1_0": ("red", 12.0), "S1_J1_0": ("red", 7.0), "J1_J2_0": ("yellow", 1.0)}
        rows = self.feed(300, lambda lane, k: arrived[lane], lambda lane, k: left[lane], lambda lane, k: signal[lane])
        middle = rows["J1_J2_0"]
        self.assertEqual([middle[f"straight_{n}"] for n in ("departures_15s", "arrivals_30s", "arrivals_300s", "green", "time_in_signal_s")],
                         [3, 6, 60, 1, 20])
        self.assertEqual([middle[f"turning_{n}"] for n in ("departures_15s", "arrivals_30s", "arrivals_300s", "green", "time_in_signal_s")],
                         [3 + 6, 12 + 18, 120 + 180, 0, 7])
        for name in ("queue", "vehicles"):
            self.assertEqual(middle[f"turning_{name}"], rows["N1_J1_0"][name] + rows["S1_J1_0"][name])
            self.assertGreater(middle[f"turning_{name}"], 0)
        self.assertEqual((middle["is_entry"], middle["green"], middle["time_in_signal_s"]), (0, 0, 1))     # yellow is not green
        self.assertTrue(all(np.isnan(rows["W_J1_0"][n]) for n in FEATURES if n.startswith(("straight_", "turning_"))))
        for lane in LANES:                  # entries only, per entry road: W, N1 and S1 (decision 0024)
            self.assertEqual((rows[lane]["entered_60s"], rows[lane]["entered_300s"]), (6 * 12 / 3, 6 * 60 / 3))

    def test_left_turn_lanes(self):
        """Decision 0024: a lane that only turns left says so; older road facts without turns count as not."""
        facts = {lane: fact | {"movements": ["left"] if lane == "N1_J1_0" else ["right", "straight"]} for lane, fact in FACTS.items()}
        builder = FeatureBuilder(facts)
        column = FEATURES.index("left_only")
        self.assertEqual(dict(zip(builder.lanes, builder._left_only.tolist())), {lane: lane == "N1_J1_0" for lane in LANES})
        self.assertTrue((self.feed(120)["N1_J1_0"]["left_only"] == 0) and column >= 0)

    def test_queue_growth(self):
        # Red all the time: one vehicle per interval arrives and queues up, from t = 60 s.
        rows = self.feed(120, arrived=lambda lane, k: 1 if k > 12 else 0)
        w = rows["W_J1_0"]
        self.assertEqual(w["vehicles"], 12)
        self.assertGreater(w["queue"], 6)
        self.assertEqual(w["queue_growth_60s"], w["queue"])                       # empty a minute ago
        self.assertGreater(w["queue_growth_30s"], 3)

    def test_gaps_and_missing_lanes_are_refused(self):
        report = SensorReport(0, 0.0, None)
        sensors = {lane: LaneSensors(report, report) for lane in LANES}
        signals = {lane: LaneSignal("red", 5.0) for lane in LANES}
        builder = FeatureBuilder(FACTS)
        builder.add(5, sensors, signals)
        with self.assertRaisesRegex(RuntimeError, "60 s"):
            builder.features()
        for time, s, g in ((15, sensors, signals), (5, sensors, signals), (10, {**sensors, "X": sensors["W_J1_0"]}, signals),
                           (10, sensors, {"W_J1_0": signals["W_J1_0"]})):
            with self.subTest(time=time), self.assertRaises(ValueError):
                builder.add(time, s, g)

    def test_no_feature_reveals_the_time_of_the_run(self):
        # The same traffic later in the run gives the same features (decision 0016, section 2).
        cycle = lambda lane, k: (k * 7 + len(lane)) % 3
        early = self.feed(700, arrived=lambda lane, k: cycle(lane, k), signal=lambda lane, k: ("red", 35.0))
        late = self.feed(1400, arrived=lambda lane, k: cycle(lane, k - 140), signal=lambda lane, k: ("red", 35.0))
        # Vehicles and queues are left out: with a red that never ends, they can only grow.
        for lane in LANES:
            for name in FEATURES:
                if not name.endswith(("vehicles", "queue")):
                    np.testing.assert_equal(early[lane][name], late[lane][name], f"{lane} {name}")


# ---------------------------------------------------------------- leakage and targets

class NoLeakage(Temporary):
    def test_the_future_cannot_change_the_features(self):
        run = read_run(write_run(self.root / "a", duration=300))
        other = read_run(write_run(self.root / "b", duration=300, noise=1))
        times, features = run_features(run)
        for cut in (60, 100, 175):
            k = cut // 5
            with self.subTest(cut=cut):
                for label, intervals in {"cut off": run.intervals[:k],
                                         "scrambled": run.intervals[:k] + other.intervals[k:]}.items():
                    new_times, new = run_features(replace(run, intervals=intervals))
                    known = new_times <= cut
                    np.testing.assert_array_equal(new[known], features[times <= cut], label)
                    if label == "scrambled":                # the check can fail: later features do change
                        self.assertFalse(np.array_equal(new[~known], features[times > cut], equal_nan=True))

    def test_targets_are_the_counts_in_the_file(self):
        directory = write_run(self.root / "a", duration=200)
        arrays = run_arrays(read_run(directory))
        counts = {(r["lane_id"], r["simulation_time_s"]): r["vehicle_count"]
                  for r in read_lines(directory / "detectors.jsonl") if r["position"] == "advance"}
        # Every 5 s from 60 s to 140 s: the last minute has no complete future.
        self.assertEqual(sorted(set(arrays["time_s"].tolist())), list(range(WARM_UP_S, 200 - HORIZON_S + 1, 5)))
        self.assertEqual(arrays["targets"].shape, (17 * 4, BLOCKS))
        for lane, time, row in zip(arrays["lane"], arrays["time_s"], arrays["targets"]):
            expected = [sum(counts[LANES[lane], time + 15 * block + s] for s in (5, 10, 15)) for block in range(BLOCKS)]
            self.assertEqual(row.tolist(), expected)
        self.assertEqual(TARGETS, ("arrivals_0_15s", "arrivals_15_30s", "arrivals_30_45s", "arrivals_45_60s"))
        self.assertFalse(set(TARGETS) & set(FEATURES))

    def test_exact_data_is_not_needed_or_read(self):
        directory = write_run(self.root / "a")
        before = data_hash(build([directory]).arrays)
        for name in ("observations.jsonl", "demand.json", "updates.jsonl", "diagnostics.jsonl", "kpis.json"):
            (directory / name).write_text("not even JSON", encoding="utf-8")
        self.assertEqual(data_hash(build([directory]).arrays), before)


# ---------------------------------------------------------------- seeds (change 3)

class HeldOutSeeds(Temporary):
    def test_test_and_unknown_seeds_are_refused(self):
        for seed in (*seeds("test"), 42, 1031):
            with self.subTest(seed=seed), self.assertRaisesRegex(HeldOutSeedError, str(seed)):
                read_run(write_run(self.root / f"1001-{seed}", seed=seed))       # a misleading name does not help

    def test_one_test_seed_stops_the_whole_build(self):
        from traffic_forecasting.__main__ import main
        runs = self.root / "runs"
        write_run(runs / "1001-fixed_time")
        write_run(runs / "1002-fixed_time", seed=9001)
        self.assertEqual(main(["--runs", str(runs), "--output", str(self.root / "out"), "--workers", "1"]), 1)
        self.assertFalse((self.root / "out").exists())

    def test_a_dataset_lists_its_seeds_and_separates_the_splits(self):
        dataset = build([write_run(self.root / name, seed=seed, controller=controller) for name, seed, controller in (
            ("a", 2001, "fixed_time"), ("b", 1002, "random_green"), ("c", 1002, "fixed_time"))])
        self.assertEqual(dataset.document["seeds"], {"train": [1002], "tuning": [2001]})
        self.assertEqual([(r["seed"], r["split"], r["controller_type"]) for r in dataset.document["runs"]],
                         [(1002, "train", "fixed_time"), (1002, "train", "random_green"), (2001, "tuning", "fixed_time")])
        train, tuning = dataset.rows("train"), dataset.rows("tuning")
        self.assertEqual((train.sum(), tuning.sum()), (2 * 13 * 4, 13 * 4))
        self.assertFalse((train & tuning).any())
        self.assertEqual(set(dataset.arrays["seed"][train].tolist()), {1002})
        for split in ("test", "all"):
            with self.subTest(split), self.assertRaises(ValueError):
                dataset.rows(split)

    def test_a_file_with_test_seeds_cannot_be_loaded(self):
        dataset = build([write_run(self.root / "a")])
        dataset.arrays["seed"][:] = 9001
        save(replace(dataset, document=dataset.document | {"data_sha256": data_hash(dataset.arrays)}), self.root / "d")
        with self.assertRaisesRegex(HeldOutSeedError, "9001"):
            load(self.root / "d")


# ---------------------------------------------------------------- files

class Files(Temporary):
    def test_same_runs_same_dataset(self):
        runs = [write_run(self.root / f"r{seed}", seed=seed) for seed in (1003, 1001, 2002)]
        first, second = build(runs), build(runs[::-1], workers=2)
        self.assertEqual(first.document, second.document)
        save(first, self.root / "d")
        loaded = load(self.root / "d")
        self.assertEqual(loaded.document, first.document)
        for name, array in first.arrays.items():
            np.testing.assert_array_equal(loaded.arrays[name], array)
            self.assertEqual(loaded.arrays[name].dtype, array.dtype)
        self.assertEqual(len(first.arrays["seed"]), first.document["rows"])
        with self.assertRaises(FileExistsError):
            save(first, self.root / "d")

    def test_a_changed_file_is_refused(self):
        dataset = build([write_run(self.root / "a")])
        save(dataset, self.root / "d")
        dataset.arrays["targets"][0, 0] += 1
        np.savez_compressed(self.root / "d" / "dataset.npz", **dataset.arrays)
        with self.assertRaisesRegex(ValueError, "does not match"):
            load(self.root / "d")

    def test_broken_runs_are_refused(self):
        def drop_interval(directory):
            path = directory / "detectors.jsonl"
            write_lines(path, [r for r in read_lines(path) if r["simulation_time_s"] != 90])

        def drop_signal(directory):
            write_lines(directory / "signals.jsonl", read_lines(directory / "signals.jsonl")[:-1])

        def repeat_row(directory):
            path = directory / "detectors.jsonl"
            write_lines(path, read_lines(path)[:1] + read_lines(path))

        def change(name, key, value, line=0):
            def apply(directory):
                rows = read_lines(directory / name)
                rows[line][key] = value
                write_lines(directory / name, rows)
            return apply

        def unfinished(directory):
            summary = json.loads((directory / "summary.json").read_text())
            (directory / "summary.json").write_text(json.dumps(summary | {"status": "failed"}))

        def no_facts(directory):
            metadata = json.loads((directory / "metadata.json").read_text())
            del metadata["lanes"]
            (directory / "metadata.json").write_text(json.dumps(metadata))

        cases = {"missing for some intervals": drop_interval, "some lanes have no": drop_signal, "reported twice": repeat_row,
                 "belongs to run": change("signals.jsonl", "run_id", str(uuid5(NAMESPACE_URL, "x"))),
                 "only 5 s": change("detectors.jsonl", "interval_s", 6),
                 "1.0.0": change("detectors.jsonl", "schema_version", "2.0.0"),
                 "time_in_signal_s cannot": change("signals.jsonl", "time_in_signal_s", 900),
                 "not a completed run": unfinished, "no road facts": no_facts}
        for number, (message, damage) in enumerate(cases.items()):
            directory = write_run(self.root / str(number))
            damage(directory)
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                read_run(directory)

    def test_unusable_sets_of_runs(self):
        run = write_run(self.root / "a")
        other = write_run(self.root / "b", seed=1002, facts={k: v for k, v in FACTS.items() if v["fed_by"] == []})
        for message, runs in {"no runs": [], "given twice": [run, run]}.items():
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                build(runs)
        # Runs of different networks (decision 0024): ``lane`` points into the ids of all their lanes.
        both, alone = build([run, other]), build([run])
        self.assertEqual(both.document["lanes"], alone.document["lanes"])       # the other's lanes are some of these
        names = np.array(both.document["lanes"])
        for k, entry in enumerate(both.document["runs"]):
            rows = both.arrays["run"] == k
            own = sorted(FACTS) if entry["seed"] == 1001 else sorted(k for k, v in FACTS.items() if v["fed_by"] == [])
            self.assertEqual(sorted(set(names[both.arrays["lane"][rows]].tolist())), own)
        with self.assertRaisesRegex(ValueError, "too short"):
            build([write_run(self.root / "c", duration=115)])


# ---------------------------------------------------------------- real SUMO

class SumoRun(Temporary):
    def setUp(self):
        super().setUp()
        from traffic_simulation.backend import binary
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def test_from_simulation_to_dataset(self):
        from traffic_simulation.collect import main
        for name in ("one", "two"):
            self.assertEqual(main(["--output", str(self.root / name), "--seeds", "1001", "2001", "--duration", "300",
                                   "--workers", "2"]), 0)
        first, second = (build(sorted((self.root / name).iterdir())) for name in ("one", "two"))
        self.assertEqual(first.document, second.document)           # simulating again gives the same data
        # 12 lanes, every 5 s from 60 s to 240 s, two seeds with two controllers each.
        self.assertEqual(first.arrays["features"].shape, (4 * 37 * 12, len(FEATURES)))
        self.assertGreater(first.arrays["targets"].sum(), 1000)
        self.assertEqual({r["controller_type"] for r in first.document["runs"]}, {"fixed_time", "random_green"})
        # Lanes between junctions know their feeders; entries have none.
        column = {name: first.arrays["features"][:, i] for i, name in enumerate(FEATURES)}
        self.assertTrue((np.isnan(column["straight_queue"]) == (column["is_entry"] == 1)).all())
        self.assertEqual((column["is_entry"] == 0).sum(), 4 * 37 * 4)

    def test_queue_estimates_equal_those_of_the_live_run(self):
        """Rebuilt from the two files, the features hold exactly what a controller saw."""
        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.runner import Runner
        from traffic_simulation.scenario import load_scenario
        seen, intervals, reports, signals = {}, [], {}, {}
        live = TraCIBackend(self.root / "live")

        def after_step(runner, data, signal_states, rows):
            if runner.steps % 5 == 0:
                seen[runner.time] = {lane: (q.vehicles, q.queue) for lane, q in runner.sensors.queues.items()}
                intervals.append((runner.time, dict(runner.sensors.reports), signals.pop(runner.time)))

        def emit_signal(row):
            signals.setdefault(row["simulation_time_s"], {})[row["lane_id"]] = LaneSignal(row["signal"], row["time_in_signal_s"])

        runner = Runner(load_scenario("varied", seed=1001, duration=600), live, lambda row: None,
                        after_step=after_step, emit_signal=emit_signal)
        try:
            runner.start()
            while runner.state == "running":
                runner.step()
        finally:
            runner.stop()
        builder, compared = FeatureBuilder(live.metadata["lanes"]), 0
        vehicles, queue = FEATURES.index("vehicles"), FEATURES.index("queue")
        for time, sensors, lights in intervals:
            builder.add(time, sensors, lights)
            if builder.ready:
                for lane, row in zip(builder.lanes, builder.features()):
                    self.assertEqual((row[vehicles], row[queue]), seen[time][lane], (time, lane))
                    compared += row[queue] > 0
        self.assertGreater(compared, 200)


if __name__ == "__main__":
    unittest.main()
