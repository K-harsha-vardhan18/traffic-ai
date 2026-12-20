"""The queueing model against SUMO (change 4, decision 0019)."""
import ast
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import numpy as np

from traffic_optimization import check as module, controller, planner, queueing, tracking
from traffic_optimization.check import (
    AHEAD_S, TEXTBOOK, VARIANTS, ExactRun, blocking_spacing, cars_by_second_of_green, check, fit, main, measure_start, predict_run,
    read_exact, scores)
from traffic_optimization.queueing import (
    PARAMETERS_FILE, Lane, LaneStart, Movement, Network, Parameters, discharge, load_parameters)
from traffic_optimization.tracking import load_rate_settings
from traffic_simulation.backend import binary
from traffic_simulation.collect import collect_run
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import HeldOutSeedError, seeds
from traffic_simulation.sensors import LaneSensors, LaneSignal, SensorReport


def write_run(directory, seed):
    """Only as much of a run as is read before its seed is checked."""
    directory.mkdir(parents=True)
    (directory / "metadata.json").write_text(json.dumps({"config": {"seed": seed}, "run_id": "x"}), encoding="utf-8")
    return directory


class Seeds(unittest.TestCase):
    def test_only_training_seeds_are_fitted(self):
        runs = lambda *values: [ExactRun(str(s), s, "fixed_time", None, {}, np.zeros((1, 1)), None, {}, None, [], {}, {}) for s in values]
        for refused in (2001, 9001, 42):
            with self.subTest(refused), self.assertRaisesRegex(HeldOutSeedError, str(refused)):
                fit(runs(1001, refused))
        with self.assertRaises(ValueError):
            fit([])

    def test_test_seeds_are_refused_before_anything_is_read(self):
        with tempfile.TemporaryDirectory() as directory:
            run = write_run(Path(directory) / "runs" / "a", 9001)
            with self.assertRaises(HeldOutSeedError):
                read_exact(run)
            with self.assertRaises(HeldOutSeedError):
                check([run], False)
            self.assertEqual(main(["--runs", str(run.parent), "--output", str(Path(directory) / "out")]), 1)
            self.assertFalse((Path(directory) / "out" / "parameters.json").exists())

    def test_training_seeds_alone_are_no_check(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "tuning"):
                check([write_run(Path(directory) / "a", 1001)], False)


class NoTrueValues(unittest.TestCase):
    def test_the_model_cannot_reach_them(self):
        """Only check.py knows updates.jsonl; the model and the tracker do not even import a reader."""
        allowed = {queueing: {"__future__", "dataclasses", "json", "pathlib", "typing"},
                   tracking: {"__future__", "collections", "dataclasses", "json", "math", "pathlib", "typing",
                              "traffic_simulation.sensors", "queueing"},
                   planner: {"__future__", "dataclasses", "itertools", "math", "numpy", "typing", "traffic_simulation.baselines", "queueing"},
                   controller: {"__future__", "functools", "json", "logging", "numpy", "pathlib", "time", "typing", "traffic_forecasting.features",
                                "traffic_forecasting.live", "traffic_forecasting.model", "traffic_simulation.baselines",
                                "traffic_simulation.controllers", "planner", "queueing", "tracking"}}
        for file, names in allowed.items():
            source = Path(file.__file__).read_text(encoding="utf-8")
            found = set()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    found |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    found.add(node.module)
            self.assertEqual(found, names)
            for word in ("updates.jsonl", "observations.jsonl", "demand.json"):
                self.assertNotIn(word, source)
        self.assertEqual({f for f in LaneStart.__dataclass_fields__},
                         {"vehicles", "queue", "recent_arrivals", "green_s", "left_since_green", "rate"})


class FullRoads(unittest.TestCase):
    NETWORK = Network({"A": Lane("A", "J1", 300, 280, (Movement(0, 1.0, "B"),)),
                       "B": Lane("B", "J2", 240, 220, (Movement(0, 1.0, None),))})

    def run_with(self, cars_when_full):
        return ExactRun("a", 1001, "fixed_time", self.NETWORK, {}, None, None, {}, None, [], {}, cars_when_full)

    def test_only_roads_between_junctions_count(self):
        # B: 240 / 20 = 12 m and 240 / 30 = 8 m; A comes from outside.
        runs = [self.run_with({"A": [10], "B": [20]}), self.run_with({"A": [], "B": [30, 0]})]
        self.assertEqual(blocking_spacing(runs), 10.0)
        with self.assertRaisesRegex(ValueError, "ever full"):
            blocking_spacing([self.run_with({"A": [40], "B": []})])


class StartOfGreen(unittest.TestCase):
    """The start delay and the head start are found again in runs that were made with them."""
    NETWORK = Network({"A": Lane("A", "J1", 280, 260, (Movement(0, 1.0, None),)),
                       "B": Lane("B", "J1", 280, 260, (Movement(0, .7, None), Movement(1, .3, None)))})

    def made_with(self, parameters, queue=20):
        """One green of 40 s after 10 s of red, for both lanes."""
        left = {name: [0] * 10 + discharge(lane, "Gg", 40, parameters) for name, lane in self.NETWORK.lanes.items()}
        intervals = []
        for end in range(5, 55, 5):
            count = {name: SensorReport(sum(values[end - 5:end]), 0.0, None) for name, values in left.items()}
            signal = LaneSignal("red", end) if end <= 10 else LaneSignal("green", end - 10)
            intervals.append(({n: LaneSensors(stop=count[n], advance=count[n]) for n in left}, dict.fromkeys(left, signal), {}))
        return ExactRun("a", 1001, "fixed_time", self.NETWORK, {"A": False, "B": True}, None, np.full((51, 2), queue),
                        {"J1": ["rr"] * 10 + ["Gg"] * 40}, None, intervals, {}, {})

    def test_found_again(self):
        for delay, head_start in ((1, 1.0), (2, 0.25), (3, 0.5), (0, 0.0)):
            true = Parameters(start_delay_s=delay, head_start=head_start)
            found = measure_start([self.made_with(true)], Parameters())
            self.assertEqual((found.start_delay_s, found.head_start), (delay, head_start))

    def test_only_greens_after_a_long_queue_count(self):
        marks = cars_by_second_of_green([self.made_with(Parameters())] * 2)
        self.assertEqual(set(marks), {("A", "Gg"), ("B", "Gg")})
        self.assertEqual({seconds: len(cars) for seconds, cars in marks["A", "Gg"].items()}, dict.fromkeys((5, 10, 15, 20, 25, 30), 2))
        self.assertEqual(cars_by_second_of_green([self.made_with(Parameters(), queue=11)]), {})


class Scores(unittest.TestCase):
    def test_errors_by_hand(self):
        count = len(AHEAD_S)
        errors = np.zeros((2, count, 2))
        errors[:, 0] = [[3, -1], [1, 1]]                        # start x lane, 15 s ahead
        values = {name: errors for name in ("nothing_changes",) + VARIANTS}
        result = {"seed": 2001, "controller": "fixed_time", "lanes": ["A", "B"], "yielding": [True, False], "linked": [False, True],
                  "cars": values, "waiting": values, "congested": np.array([[True, False], [False, False]]),
                  "late_red": np.zeros((2, count, 2), dtype=bool)}
        document = scores([result])
        self.assertEqual(document["all"]["cars"]["alone"]["15"], {"n": 4, "mae": 1.5, "bias": 1.0})
        self.assertEqual(document["congested"]["cars"]["alone"]["15"], {"n": 1, "mae": 3.0, "bias": 3.0})
        self.assertEqual(document["all"]["cars_yielding_lanes"]["alone"]["15"], {"n": 2, "mae": 2.0, "bias": 2.0})
        self.assertEqual(document["all"]["cars_per_lane"]["B"]["alone"]["15"], {"n": 2, "mae": 1.0, "bias": 0.0})
        self.assertIsNone(document["all"]["standing_queue_late_in_red"]["alone"]["15"])
        self.assertIsNone(document["congested"]["cars_between_junctions"]["alone"]["15"])


class CommittedValues(unittest.TestCase):
    def test_the_file_says_what_it_was_made_from_and_passes(self):
        document = json.loads(PARAMETERS_FILE.read_text(encoding="utf-8"))
        self.assertTrue(document["fitted_on_seeds"] and set(document["fitted_on_seeds"]) <= set(seeds("train")))
        result = document["tuning_scores"]
        self.assertEqual((result["seeds"], result["runs"]), (seeds("tuning"), 20))
        errors = {name: values["60"]["mae"] for name, values in result["congested"]["cars"].items()}
        for variant in ("alone", "in_use"):                     # the pass mark of decision 0019
            self.assertLess(errors[variant], min(errors["nothing_changes"], errors["textbook"]), variant)
        with tempfile.TemporaryDirectory() as directory:
            for change in ({"format": "other"}, {"fitted_on_seeds": []}):
                path = Path(directory) / "parameters.json"
                path.write_text(json.dumps(document | change), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_parameters(path)


class SumoCheck(unittest.TestCase):
    """Ten minutes of the jammed scenario in real SUMO, with a tuning seed."""

    @classmethod
    def setUpClass(cls):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            raise unittest.SkipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            raise unittest.SkipTest("Install simulation dependencies")
        cls.directory = Path(tempfile.mkdtemp())
        config = load_scenario("medium", seed=2001, duration=600)
        cls.path = cls.directory / "run"
        collect_run(config, "random_green", cls.path, exact=True)
        cls.run_ = read_exact(cls.path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.directory, ignore_errors=True)

    def error(self, parameters, variant):
        starts, cars, _ = predict_run(self.run_, parameters, load_rate_settings(), variant, ahead_s=(60,))
        true = self.run_.vehicles[starts + 60]
        congested = self.run_.queue[starts] >= module.CONGESTED
        self.assertGreater(congested.sum(), 100)
        return (float(np.abs(cars[:, 0] - true)[congested].mean()),
                float(np.abs(self.run_.vehicles[starts] - true)[congested].mean()))

    def test_it_beats_nothing_changes_and_the_textbook(self):
        model, nothing = self.error(load_parameters(), "alone")
        textbook, _ = self.error(TEXTBOOK, "textbook")
        self.assertLess(model, nothing)
        # 0.62 in this run since roads between junctions are full at 12 m per car (decision 0022); 0.43 on all tuning seeds
        self.assertLess(model, 0.65 * textbook)

    def test_the_recorded_run(self):
        run = self.run_
        self.assertEqual((run.seed, run.controller, run.seconds, len(run.intervals)), (2001, "random_green", 600, 120))
        self.assertEqual({len(states) for states in run.states.values()}, {600})
        self.assertEqual({lane for lane, gives_way in run.yielding.items() if gives_way},
                         {f"{side}{k}_J{k}_0" for side in "NS" for k in (1, 2, 3)})
        # Cars are neither lost nor invented between SUMO's counts and the sensors: what entered and
        # left over the sensors is what is on the road, except for the few metres outside them.
        lanes = list(run.network.lanes)
        for i, lane in enumerate(lanes):
            came = sum(sensors[lane].advance.vehicle_count for sensors, _, _ in run.intervals)
            left = sum(sensors[lane].stop.vehicle_count for sensors, _, _ in run.intervals)
            self.assertAlmostEqual(came - left, run.vehicles[600, i], delta=3)

    def test_full_roads_were_recorded(self):
        between = [lane for lane in self.run_.network.lanes if self.run_.network.feeders(lane)]
        counts = [cars for lane in between for cars in self.run_.cars_when_full[lane]]
        self.assertGreater(len(counts), 3)
        # 286 m between the junctions: more road per car than standing cars need (decision 0022).
        self.assertTrue(9 < blocking_spacing([self.run_]) < 16, blocking_spacing([self.run_]))

    def test_an_incomplete_file_is_refused(self):
        damaged = self.directory / "damaged"
        shutil.copytree(self.path, damaged)
        lines = (damaged / "updates.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
        for broken in (lines[:-1], lines[:300] + lines[301:]):
            (damaged / "updates.jsonl").write_text("".join(broken), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_exact(damaged)


if __name__ == "__main__":
    unittest.main()
