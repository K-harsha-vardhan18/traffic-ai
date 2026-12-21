"""How the settings of the predictive controller were chosen (decision 0021)."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from traffic_optimization import tune as module
from traffic_optimization.controller import FORECASTS, SETTINGS_FILE
from traffic_optimization.tune import GRID, main, tune
from traffic_simulation.backend import binary
from traffic_simulation.baselines import settings_of
from traffic_simulation.controllers import ControllerConfig
from traffic_simulation.seeds import HeldOutSeedError, seeds
from traffic_simulation.tune import combinations


class Choice(unittest.TestCase):
    def test_tuning_seeds_only(self):
        for chosen in ([1001], [2001, 9001], [42], []):
            with self.subTest(chosen), self.assertRaises(HeldOutSeedError):
                tune(chosen)

    def test_the_kind_of_forecast_is_compared_with_the_best_settings(self):
        delays = {"expected": 10.0, "range": 12.0, "last_minute": 10.0}
        other = {"finished": 9, "vehicles": 10, "mean_stops": 1, "longest_wait_s": 5, "long_waits": 0, "longest_red_s": 4,
                 "longest_red_by_road_s": {}, "roads": {}, "spillbacks_between_junctions": 0, "green_into_full_road_s": 0.0, "blocked_between_junctions_s": 0.0, "blocked_entries_s": 0.0, "passed_on_spillbacks": 0, "longest_chain_roads": 0, "simulated_s": 60.0, "controller_fallbacks": 0, "teleports": 0, "collisions": 0}

        def run_all(configs, *_):
            return [{"controller": c.controller.type, "seed": c.seed, **other,
                     "mean_delay_s": c.seed + (delays[c.controller.settings["forecast"]] if c.controller.settings else 50)} for c in configs]
        best = combinations(GRID)[3]
        tuned = {"settings": {"predictive": best}, "tuned_on": {}, "tried": {"predictive": []}}
        with mock.patch.object(module, "run_all", run_all), mock.patch.object(module, "tune_controllers", lambda *_: tuned):
            document = tune([2001, 2002])
            delays["range"] = 9.0
            changed = tune([2001, 2002])
        self.assertEqual(document["settings"], best | {"forecast": "expected"})         # a tie changes nothing
        self.assertEqual([(r["forecast"], r["change_to_expected_s"]) for r in document["forecasts"]], [("expected", 0), ("range", 2), ("last_minute", 0)])
        self.assertEqual(changed["settings"], best | {"forecast": "range"})
        self.assertEqual([row["controller"] for row in document["tuning_scores"]], ["predictive", "fixed_time"])
        self.assertEqual(document["tuning_scores"][0]["change_to_fixed_time_s"], -40)
        self.assertEqual(changed["tuning_scores"][0]["change_to_fixed_time_s"], -41)


class CommittedSettings(unittest.TestCase):
    def test_they_are_the_best_of_the_grid_on_the_tuning_seeds(self):
        document = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(document["tuned_on"], {"scenario_id": "varied", "seeds": seeds("tuning"), "duration_s": 3600, "measure": "mean_delay_s"})
        self.assertEqual([row["settings"] for row in document["tried"]], combinations(GRID))        # nothing was left out or added
        best = min(document["tried"], key=lambda row: row["mean_delay_s"])
        self.assertEqual([row["forecast"] for row in document["forecasts"]], list(FORECASTS))
        kind = min(document["forecasts"], key=lambda row: row["mean_delay_s"])["forecast"]
        self.assertEqual(document["settings"], best["settings"] | {"forecast": kind})
        self.assertEqual(document["forecasts"][0]["mean_delay_s"], best["mean_delay_s"])            # the same runs twice
        self.assertEqual(settings_of(ControllerConfig("predictive")), document["settings"])


class SumoCheck(unittest.TestCase):
    def test_a_small_tuning(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        grid = {"long_wait_weight": (0.5,), "horizon_s": (60,), "shortest_green_s": (5, 10), "longest_red_s": (120,), "forecast": ("expected",)}
        real = module.tune
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()):
            with mock.patch.object(module, "tune", lambda chosen, workers, report: real([2001], 120, workers, grid, report, "medium")):
                output = Path(directory) / "out"
                self.assertEqual(main(["--output", str(output), "--workers", "1"]), 0)
                self.assertEqual(main(["--output", str(output), "--workers", "1"]), 1)      # never overwrites
            document = json.loads((output / "predictive.json").read_text(encoding="utf-8"))
        self.assertEqual((len(document["tried"]), len(document["forecasts"])), (2, 3))
        self.assertIn("fixed_time", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
