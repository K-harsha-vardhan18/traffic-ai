"""The arrival model, its scores and the seed rules (decision 0017, plan step 19)."""
from dataclasses import replace
import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from traffic_forecasting import final_test, train as train_command
from traffic_forecasting.dataset import BLOCKS, Dataset, load as load_dataset, save as save_dataset
from traffic_forecasting.features import FEATURES
from traffic_forecasting.model import (
    DEFAULT_VERSION, HORIZONS_S, MODELS_DIR, Prediction, Settings, check_forecast, fit, load, messages, save, train)
from traffic_forecasting.scores import score, simple_forecasts
from traffic_simulation import seeds as seed_split
from traffic_simulation.observations import repository_root, validator
from traffic_simulation.seeds import HeldOutSeedError, require_test, require_training, seeds

QUICK = Settings(rounds=5, min_child_weight=1, threads=2)
RUN = "00000000-0000-4000-8000-000000000001"
CHECK = Path(__file__).with_name("arrivals-2-check.json")


def synthetic(seed_list=(1001, 1002, 2001), rows=300, change=0) -> Dataset:
    """Rows whose arrivals follow the last minute's, so there is something to learn."""
    rng = np.random.default_rng(1)
    n = rows * len(seed_list)
    features = rng.uniform(0, 10, (n, len(FEATURES))).astype(np.float32)
    minute = rng.integers(0, 20, n)
    features[:, FEATURES.index("arrivals_60s")] = minute
    features[:, FEATURES.index("is_entry")] = rng.integers(0, 2, n)
    targets = rng.poisson(minute[:, None] / 4, (n, BLOCKS)).astype(np.int16)
    per_row = np.repeat(np.array(seed_list, dtype=np.int32), rows)
    targets[per_row >= 2000] += change
    runs = [{"seed": s, "split": seed_split.split_of(s), "scenario_id": "varied", "controller_type": "fixed_time"} for s in seed_list]
    return Dataset({"features": features, "targets": targets, "seed": per_row, "run": np.repeat(np.arange(len(seed_list), dtype=np.int16), rows),
                    "lane": np.zeros(n, dtype=np.int16), "time_s": np.tile(np.arange(rows, dtype=np.int32) * 5 + 60, len(seed_list))},
                   {"runs": runs, "data_sha256": "0" * 64, "software": {"python": "test"}})


class Temporary(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)


# ---------------------------------------------------------------- seeds (change 3)

class OnlyTrainingSeeds(Temporary):
    def test_guards(self):
        require_training(seeds("train"))
        require_test(seeds("test"))
        for refused in (*seeds("tuning"), *seeds("test"), 42):
            with self.subTest(refused), self.assertRaisesRegex(HeldOutSeedError, str(refused)):
                require_training([1001, refused])
        for refused in (1001, 2001, 42):
            with self.subTest(refused), self.assertRaises(HeldOutSeedError):
                require_test([9001, refused])

    def test_fitting_on_any_other_seed_fails(self):
        data = synthetic().arrays
        for refused in (2001, 9001, 42):
            labels = np.full(len(data["seed"]), 1001)
            labels[-1] = refused                        # a single row is enough
            with self.subTest(refused), self.assertRaisesRegex(HeldOutSeedError, str(refused)):
                fit(data["features"], data["targets"], labels, QUICK)
        with self.assertRaises(ValueError):
            fit(data["features"][:0], data["targets"][:0], data["seed"][:0], QUICK)

    def test_tuning_rows_do_not_influence_the_model(self):
        raw = lambda model: [bytes(b.save_raw("ubj")) for b in model.expected + model.ranges]
        first = train(synthetic(), settings=QUICK)
        self.assertEqual(raw(first), raw(train(synthetic(change=50), settings=QUICK)))
        self.assertEqual(raw(first), raw(train(synthetic(), settings=QUICK)))                  # repeatable
        self.assertNotEqual(raw(first), raw(train(synthetic((1001, 1002, 1003), change=50), settings=QUICK)))
        self.assertEqual(first.document["training"]["seeds"], [1001, 1002])

    def test_a_model_that_lists_other_seeds_cannot_be_loaded(self):
        save(train(synthetic(), "m", QUICK), self.root / "m")
        path = self.root / "m" / "model.json"
        document = json.loads(path.read_text())
        load(self.root / "m")
        for listed, error in (([1001, 2001], HeldOutSeedError), ([9001], HeldOutSeedError), ([], ValueError)):
            path.write_text(json.dumps(document | {"training": document["training"] | {"seeds": listed}}))
            with self.subTest(listed), self.assertRaises(error):
                load(self.root / "m")


# ---------------------------------------------------------------- the model

class Model(Temporary):
    def test_it_learns_and_its_values_are_ordered(self):
        data = synthetic()
        prediction = train(data, settings=replace(QUICK, rounds=60)).predict(data.arrays["features"])
        minute = data.arrays["features"][:, FEATURES.index("arrivals_60s")]
        self.assertGreater(np.corrcoef(prediction.expected[:, -1], minute)[0, 1], 0.9)
        self.assertEqual(prediction.expected.shape, (900, len(HORIZONS_S)))
        self.assert_ordered(prediction)

    def assert_ordered(self, p: Prediction):
        self.assertTrue((p.low >= 0).all())
        self.assertTrue((p.low <= p.expected).all() and (p.expected <= p.high).all())
        for values in (p.expected, p.low, p.high):
            self.assertTrue((np.diff(values, axis=1) >= 0).all())

    def test_order_is_enforced_when_the_boosters_disagree(self):
        class Fixed:
            def __init__(self, values):
                self.values = np.array(values, dtype=np.float32)

            def predict(self, data):
                return self.values

        from traffic_forecasting.model import ArrivalModel
        model = ArrivalModel([Fixed([1]), Fixed([1]), Fixed([1]), Fixed([1])],
                             [Fixed([[3, -1]]), Fixed([[1.5, 1.8]]), Fixed([[1, 9]]), Fixed([[3.5, 8]])], {"version": "x"})
        p = model.predict(np.zeros((1, len(FEATURES))))
        self.assertEqual((p.expected.tolist(), p.low.tolist(), p.high.tolist()),
                         ([[1, 2, 3, 4]], [[0, 1.5, 1.5, 3.5]], [[3, 3, 9, 9]]))
        self.assert_ordered(p)

    def test_wrong_number_of_features(self):
        model = train(synthetic(), settings=QUICK)
        for shape in ((3, len(FEATURES) - 1), (len(FEATURES),)):
            with self.subTest(shape), self.assertRaises(ValueError):
                model.predict(np.zeros(shape))

    def test_files(self):
        data = synthetic()
        model = train(data, "m", QUICK)
        with self.assertRaisesRegex(ValueError, "must be named m"):
            save(model, self.root / "other")
        save(model, self.root / "m")
        with self.assertRaises(FileExistsError):
            save(model, self.root / "m")
        loaded = load(self.root / "m")
        before, after = model.predict(data.arrays["features"]), loaded.predict(data.arrays["features"])
        for name in ("expected", "low", "high"):
            np.testing.assert_array_equal(getattr(before, name), getattr(after, name))
        # Renamed, damaged or made for other features.
        shutil.copytree(self.root / "m", self.root / "renamed")
        with self.assertRaisesRegex(ValueError, "contains version m"):
            load(self.root / "renamed")
        shutil.copytree(self.root / "m", self.root / "a" / "m")
        with (self.root / "a" / "m" / "range-60s.ubj").open("ab") as file:
            file.write(b"x")
        with self.assertRaisesRegex(ValueError, "does not match"):
            load(self.root / "a" / "m")
        path = self.root / "m" / "model.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"features": ["something"]}))
        with self.assertRaisesRegex(ValueError, "other features"):
            load(self.root / "m")

    def test_contract(self):
        validate = validator(repository_root() / "packages/contracts/schemas/TrafficForecast.schema.json")
        prediction = train(synthetic(), settings=QUICK).predict(synthetic().arrays["features"][:2])
        rows = messages(prediction, RUN, 70.0, {"W_J1_0": "J1", "J1_J2_0": "J2"}, "arrivals-1")
        self.assertEqual([(r["lane_id"], r["intersection_id"], r["horizon_s"]) for r in rows],
                         [(lane, j, h) for lane, j in (("W_J1_0", "J1"), ("J1_J2_0", "J2")) for h in (15, 30, 45, 60)])
        for row in rows:
            validate(row)
            check_forecast(row)
        self.assertEqual(len({r["forecast_id"] for r in rows}), 8)
        self.assertEqual(rows[7]["expected_vehicles"], prediction.expected[1, 3])
        for change in ({"low_vehicles": 99.0}, {"high_vehicles": -1.0}):
            with self.assertRaises(ValueError):
                check_forecast(rows[0] | change)
        for change in ({"schema_version": "1.0.0"}, {"range_percent": 0}, {"range_percent": 101}, {"predicted_queue_length_vehicles": 3}):
            with self.subTest(change), self.assertRaises(Exception):
                validate(rows[0] | change)
        with self.assertRaises(ValueError):
            messages(prediction, RUN, 70.0, {"W_J1_0": "J1"}, "arrivals-1")


# ---------------------------------------------------------------- scores

class Scores(unittest.TestCase):
    def test_by_hand(self):
        features = np.zeros((4, len(FEATURES)))
        for name, values in {"arrivals_15s_lag1": [1, 2, 0, 0], "arrivals_15s_lag2": [1, 0, 0, 0], "arrivals_300s": [20, 40, 0, 20],
                             "is_entry": [1, 1, 0, 0], "queue": [0, 16, 15.9, 0]}.items():
            features[:, FEATURES.index(name)] = values
        simple = simple_forecasts(features)
        self.assertEqual(simple["last_period"].tolist(), [[1, 2, 2, 2], [2, 2, 2, 2], [0] * 4, [0] * 4])
        self.assertEqual(simple["average_5min"].tolist(), [[1, 2, 3, 4], [2, 4, 6, 8], [0] * 4, [1, 2, 3, 4]])
        targets = np.array([[1, 1, 1, 1], [0, 0, 0, 0], [2, 0, 0, 0], [5, 0, 0, 0]])
        level = np.ones((4, 4))
        result = score(Prediction(2 * level, level, 3 * level), targets, features, np.array([2001, 2001, 2002, 2002]),
                       np.array(["fixed_time", "random_green", "fixed_time", "fixed_time"]))
        first = result["groups"]["all"]["horizons_s"]["15"]         # true: 1, 0, 2, 5; range 1 to 3
        self.assertEqual(first, {"mean_arrivals": 2.0, "mae": {"model": 1.5, "last_period": 2.25, "average_5min": 2.0}, "bias": 0.0,
                                 "below_range_percent": 25.0, "inside_range_percent": 50.0, "above_range_percent": 25.0, "range_width": 2.0})
        self.assertEqual({name: group["rows"] for name, group in result["groups"].items()},
                         {"all": 4, "fixed_time": 3, "random_green": 1, "entry_roads": 2, "between_junctions": 2, "long_queues": 1})
        self.assertEqual(result["groups"]["all"]["horizons_s"]["60"]["mean_arrivals"], (4 + 0 + 2 + 5) / 4)
        self.assertEqual(result["per_seed_60s"]["2001"]["mae"]["model"], 2.0)      # true: 4 and 0
        self.assertEqual(result["seeds"], [2001, 2002])


# ---------------------------------------------------------------- the committed model

class CommittedModel(unittest.TestCase):
    def test_it_lists_the_training_seeds_and_only_tuning_scores(self):
        document = load().document
        self.assertEqual(document["version"], DEFAULT_VERSION)
        self.assertEqual(document["training"]["seeds"], seeds("train"))
        self.assertEqual(document["training"]["controllers"], ["fixed_time", "random_green"])
        self.assertEqual(document["tuning_scores"]["seeds"], seeds("tuning"))
        self.assertEqual([path.name for path in MODELS_DIR.rglob("*.json")], ["model.json"])    # no final test report

    def test_it_beats_both_simple_forecasts_in_every_group(self):
        groups = load().document["tuning_scores"]["groups"]
        self.assertEqual(len(groups), 8)            # with one group per network (decision 0024)
        self.assertEqual({"scenario:varied", "scenario:grid"} - set(groups), set())
        for name, group in groups.items():
            for horizon, s in group["horizons_s"].items():
                with self.subTest(name, horizon=horizon):
                    self.assertLess(s["mae"]["model"], min(s["mae"]["last_period"], s["mae"]["average_5min"]))
                    # 80% intended. On the grid a lane gets 0.5 cars in 15 s on average: with whole cars a
                    # range of 0 to 1 already holds 92% (decision 0024), so the upper bound only stops a useless range.
                    self.assertTrue(78 <= s["inside_range_percent"] <= 93)

    def test_it_predicts_what_it_predicted_when_it_was_trained(self):
        check = json.loads(CHECK.read_text(encoding="utf-8"))
        prediction = load().predict(np.array(check["features"], dtype=float))
        for name in ("expected", "low", "high"):
            np.testing.assert_allclose(getattr(prediction, name), np.array(check[name]), atol=1e-4, err_msg=name)


# ---------------------------------------------------------------- commands

class Commands(Temporary):
    def run_main(self, main, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main([str(a) for a in arguments])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue() + err.getvalue()

    def test_train_saves_a_model_predictions_and_matching_scores(self):
        from traffic_forecasting.dataset import FORMAT, TARGETS, data_hash
        dataset = synthetic()
        save_dataset(replace(dataset, document=dataset.document | {
            "format": FORMAT, "features": list(FEATURES), "targets": list(TARGETS), "data_sha256": data_hash(dataset.arrays)}), self.root / "d")
        with patch.object(train_command, "train", lambda data, version: train(data, version, QUICK)):
            code, output = self.run_main(train_command.main, "--dataset", self.root / "d", "--output", self.root / "o", "--version", "m")
            self.assertEqual(code, 0, output)
            self.assertEqual(self.run_main(train_command.main, "--dataset", self.root / "d", "--output", self.root / "o")[0], 1)
        model = load(self.root / "o" / "m")
        self.assertEqual(model.document["training"]["dataset_sha256"], load_dataset(self.root / "d").document["data_sha256"])
        # Recompute the headline scores from the saved predictions, without the scoring code.
        with np.load(self.root / "o" / "predictions.npz") as saved:
            self.assertEqual(set(saved["seed"].tolist()), {2001})
            true = saved["targets"].sum(axis=1)
            mae = sum(abs(float(a) - int(b)) for a, b in zip(saved["expected"][:, 3], true)) / len(true)
            inside = sum(l <= t <= h for l, t, h in zip(saved["low"][:, 3], true, saved["high"][:, 3])) / len(true)
        scores = model.document["tuning_scores"]["groups"]["all"]["horizons_s"]["60"]
        self.assertAlmostEqual(scores["mae"]["model"], mae, places=3)
        self.assertAlmostEqual(scores["inside_range_percent"], 100 * inside, places=1)

    def test_the_final_test_needs_a_confirmation(self):
        with patch.object(final_test, "final_test") as never:
            code, output = self.run_main(final_test.main, "--model", MODELS_DIR / DEFAULT_VERSION, "--output", self.root / "o")
        self.assertEqual(code, 2)
        self.assertIn("--this-is-the-final-model", output)
        never.assert_not_called()

    def test_the_final_test_with_substitute_seeds(self):
        """Seeds 7001 and 7002 stand in for the test seeds, which no test may simulate."""
        from traffic_simulation.backend import binary
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        with patch.dict(seed_split.SPLITS, {"test": range(7001, 7003)}):
            report = final_test.final_test(MODELS_DIR / DEFAULT_VERSION, self.root / "o", duration=300, scenarios=["varied", "low"])
        self.assertEqual(report, json.loads((self.root / "o" / "report.json").read_text()))
        self.assertEqual(report["scores"]["seeds"], [7001, 7002])
        self.assertEqual(report["trained_on_seeds"], seeds("train"))
        self.assertEqual(report["trained_on_scenarios"], ["grid", "varied"])
        self.assertEqual(report["scenarios"], ["varied", "low"])
        # Only varied counts in the main scores; low (never trained on) is scored on its own (decision 0026).
        self.assertEqual(report["scores"]["groups"]["all"]["rows"], 4 * 37 * 12)
        self.assertEqual(list(report["not_trained_on"]), ["low"])
        self.assertEqual(report["not_trained_on"]["low"]["seeds"], [7001, 7002])
        self.assertEqual(report["not_trained_on"]["low"]["groups"]["all"]["rows"], 4 * 37 * 12)
        for scenario in ("varied", "low"):
            self.assertEqual(sorted(p.name for p in (self.root / "o" / "runs" / scenario).iterdir()),
                             [f"{s}-{c}" for s in (7001, 7002) for c in ("fixed_time", "random_green")])

    def test_the_final_test_needs_a_scenario_the_model_learned(self):
        with self.assertRaisesRegex(ValueError, "trained on: grid, varied"):
            final_test.final_test(MODELS_DIR / DEFAULT_VERSION, self.root / "o", scenarios=["low"])


if __name__ == "__main__":
    unittest.main()
