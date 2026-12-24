"""The experiment comparison and the second driving model (plan step 28, change 11, decision 0026)."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from traffic_simulation import experiment, report, seeds as seed_split
from traffic_simulation.compare import run_once
from traffic_simulation.experiment import make_header, plan, read_runs, run_experiment, write_report
from traffic_simulation.report import analyse, charts, markdown, not_winning, paired, rank_changes, verdict
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import HeldOutSeedError

SVG = "{http://www.w3.org/2000/svg}"


def run(scenario, model, controller, seed, delay, vehicles=100):
    return {"scenario_id": scenario, "car_following": model, "controller": controller, "seed": seed, "mean_delay_s": delay,
            "vehicles": vehicles, "finished": 90, "mean_stops": 2.0, "longest_wait_s": 50.0, "long_waits": 2,
            "longest_red_s": 40.0, "longest_red_by_road_s": {"A_J1": 40.0},
            "roads": {"A_J1": {"vehicles": vehicles, "mean_delay_s": delay, "longest_wait_s": 50.0, "long_waits": 2}},
            "spillbacks_between_junctions": 1, "green_into_full_road_s": 30.0, "blocked_between_junctions_s": 20.0,
            "blocked_entries_s": 100.0, "passed_on_spillbacks": 1, "longest_chain_roads": 2, "simulated_s": 3600.0,
            "controller_fallbacks": 0, "teleports": 0, "collisions": 0,
            "decision_ms": {"mean": 100.0, "p99": 200.0, "longest": 300.0} if controller == "predictive" else None}


# Worked out by hand (seeds 2001-2003). Krauss: predictive minus actuated -10, -5, -10 (mean -8.33, sd 2.89,
# 95% half width 4.303 * 2.89 / sqrt(3) = 7.17: better); minus fixed_time -50, +20, -40 (no clear difference).
# IDM: actuated gets faster, predictive minus it +10, +12, +11 (mean 11, sd 1, half width 2.48: worse), so the
# two swap places.
DELAYS = {"Krauss": {"predictive": (100, 110, 120), "actuated": (110, 115, 130), "fixed_time": (150, 90, 160)},
          "IDM": {"predictive": (100, 110, 120), "actuated": (90, 98, 109), "fixed_time": (150, 90, 160)}}


def hand_runs(scenario="varied"):
    return [run(scenario, model, controller, 2001 + i, delay)
            for model, by in DELAYS.items() for controller, values in by.items() for i, delay in enumerate(values)]


class Verdicts(unittest.TestCase):
    def test_verdict_needs_the_whole_interval_on_one_side(self):
        self.assertEqual(verdict(-5, 4.9), "better")
        self.assertEqual(verdict(-5, 5), "no clear difference")      # touches 0
        self.assertEqual(verdict(5, 4.9), "worse")
        self.assertEqual(verdict(-5, None), "no clear difference")   # one seed: no interval

    def test_paired_by_hand(self):
        result = paired({1: 100, 2: 110, 3: 120}, {1: 110, 2: 115, 3: 130})
        self.assertEqual((result["mean_s"], result["interval_s"], result["better_on_seeds"], result["verdict"]),
                         (-8.33, 7.17, 3, "better"))
        with self.assertRaises(ValueError):
            paired({1: 1.0}, {2: 1.0})


class Analysis(unittest.TestCase):
    def setUp(self):
        self.analysis = analyse(hand_runs())

    def test_differences_and_ranks_by_hand(self):
        krauss, idm = self.analysis["varied"]["Krauss"], self.analysis["varied"]["IDM"]
        self.assertEqual(krauss["seeds"], [2001, 2002, 2003])
        self.assertEqual(krauss["rank"], {"predictive": 1, "actuated": 2, "fixed_time": 3})
        self.assertEqual(idm["rank"], {"actuated": 1, "predictive": 2, "fixed_time": 3})
        self.assertEqual(krauss["subject_vs"]["actuated"]["verdict"], "better")
        self.assertEqual((krauss["subject_vs"]["fixed_time"]["mean_s"], krauss["subject_vs"]["fixed_time"]["better_on_seeds"],
                          krauss["subject_vs"]["fixed_time"]["verdict"]), (-23.33, 2, "no clear difference"))
        self.assertEqual((idm["subject_vs"]["actuated"]["mean_s"], idm["subject_vs"]["actuated"]["interval_s"],
                          idm["subject_vs"]["actuated"]["verdict"]), (11.0, 2.48, "worse"))
        self.assertEqual(krauss["subject_decision_ms"], {"runs": 3, "median_mean": 100.0, "median_p99": 200.0,
                                                         "paused_runs": 0, "longest_unpaused": 300.0})

    def test_a_run_stopped_while_the_computer_slept_does_not_swamp_the_decision_time(self):
        times = [{"mean": 100.0, "p99": 200.0, "longest": 300.0}, {"mean": 120.0, "p99": 220.0, "longest": 400.0},
                 {"mean": 50_000.0, "p99": 210.0, "longest": 36_000_000.0}]
        self.assertEqual(report.decision_time(times), {"runs": 3, "median_mean": 120.0, "median_p99": 210.0,
                                                       "paused_runs": 1, "longest_unpaused": 400.0})
        self.assertIsNone(report.decision_time([]))

    def test_rank_changes_and_cases_without_a_win(self):
        self.assertEqual(rank_changes(self.analysis), {"varied": [
            {"controller": "predictive", "ranks": {"Krauss": 1, "IDM": 2}},
            {"controller": "actuated", "ranks": {"Krauss": 2, "IDM": 1}}]})
        cases = not_winning(self.analysis)
        self.assertEqual([(c["car_following"], c["controller"], c["verdict"]) for c in cases],
                         [("IDM", "actuated", "worse"), ("Krauss", "fixed_time", "no clear difference"),
                          ("IDM", "fixed_time", "no clear difference")])

    def test_one_driving_model_has_no_rank_changes(self):
        only = analyse([r for r in hand_runs() if r["car_following"] == "Krauss"])
        self.assertEqual(rank_changes(only), {})

    def test_charts_are_svg_with_one_mark_per_controller_and_model(self):
        drawn = charts("varied", self.analysis["varied"])
        self.assertEqual(sorted(drawn), ["varied-delay.svg", "varied-paired.svg"])
        for name, expected in (("varied-delay.svg", 3 * 2), ("varied-paired.svg", 2 * 2)):
            root = ET.fromstring(drawn[name])
            marks = [c for c in root.iter(f"{SVG}circle") if c.find(f"{SVG}title") is not None]
            self.assertEqual(len(marks), expected, name)
            self.assertEqual(len(list(root.iter(f"{SVG}circle"))) - len(marks), 2, "a legend entry per driving model")
        self.assertIn("prefers-color-scheme:dark", drawn["varied-delay.svg"])
        lines = ET.fromstring(drawn["varied-paired.svg"]).iter(f"{SVG}line")
        self.assertEqual(sum(line.get("stroke-width") == "2" for line in lines), 4, "an interval line per difference")

    def test_the_axis_covers_every_value(self):
        self.assertEqual(report.ticks(0, 218.6), [0, 50, 100, 150, 200, 250])
        self.assertEqual(report.ticks(-81.3, 8.2), [-100, -80, -60, -40, -20, 0, 20])

    def test_markdown_by_hand(self):
        header = make_header(False, "abc", ["varied"], seed_list=[2001, 2002, 2003])
        files = {"varied": list(charts("varied", self.analysis["varied"]))}
        text = markdown(header, self.analysis, files)
        self.assertIn("(development run, not the final result)", text)
        self.assertIn("| `varied` | Krauss | 1 of 3 | -8.3 s ± 7.2 (better, 3/3) | -23.3 s ± ", text)
        self.assertIn("| `varied` | IDM | 2 of 3 | +11.0 s ± 2.5 (worse, 0/3) |", text)
        self.assertIn("- `varied`, IDM: against `actuated` +11.0 s ± 2.5 (worse; better on 0 of 3 seeds)", text)
        self.assertIn("Changed: `predictive` 1 -> 2, `actuated` 2 -> 1.", text)
        self.assertIn("![varied: average delay](charts/varied-delay.svg)", text)
        self.assertIn("| `actuated` | 2 | 118.3 s ± ", text)
        self.assertIn("There are 4 paired comparisons", text)
        self.assertIn("`predictive` decision time, median of its 3 runs: 100 ms on average, 200 ms at the 99th percentile; "
                      "longest decision 300 ms.", text)
        self.assertNotIn("pause of over", text)
        self.assertIn("may not be quoted as results", text)

    def test_forecast_section(self):
        def group(arrivals, model):
            return {"horizons_s": {"60": {"mean_arrivals": arrivals, "inside_range_percent": 80.4,
                                          "mae": {"model": model, "average_5min": model + 0.5, "last_period": model + 1}}}}
        forecast = {"model_version": "arrivals-2", "trained_on_scenarios": ["grid", "varied"], "teleports": 0, "colliding_vehicles": 2,
                    "scores": {"groups": {"all": group(7, 1.5), "scenario:grid": group(5, 1.0), "scenario:varied": group(9, 2.0)}},
                    "not_trained_on": {"grid-jam": {"groups": {"all": group(8, 1.6)}}}}
        header = make_header(False, "abc", ["varied"], seed_list=[2001, 2002, 2003])
        text = markdown(header, self.analysis, {"varied": []}, forecast)
        self.assertIn("| grid | 5.00 | 1.00 | 1.50 | 2.00 | 80% |", text)
        self.assertIn("| all trained scenarios | 7.00 | 1.50 | 2.00 | 2.50 | 80% |", text)
        self.assertIn("| grid-jam (not trained on) | 8.00 | 1.60 | 2.10 | 2.60 | 80% |", text)
        self.assertIn("vehicles in collisions: 2", text)


class Plan(unittest.TestCase):
    def test_development_refuses_test_seeds(self):
        with self.assertRaises(HeldOutSeedError):
            make_header(False, "abc", seed_list=[9001])
        self.assertEqual(make_header(False, "abc")["seeds"], seed_split.seeds("tuning"))

    def test_the_final_run_is_the_whole_plan_on_test_seeds(self):
        header = make_header(True, "abc")
        self.assertEqual((header["seeds"], header["scenarios"], header["car_following"], header["duration_s"]),
                         (seed_split.seeds("test"), ["varied", "grid", "grid-jam"], ["Krauss", "IDM"], None))
        with self.assertRaises(HeldOutSeedError):
            make_header(True, "abc", seed_list=[2001])
        with self.assertRaisesRegex(ValueError, "not narrowed: scenarios"):
            make_header(True, "abc", ["varied"])
        with self.assertRaisesRegex(ValueError, "not narrowed: controllers"):
            make_header(True, "abc", controllers=["fixed_time"])
        with self.assertRaisesRegex(ValueError, "not narrowed: duration_s"):
            make_header(True, "abc", duration_s=60)
        configs = plan(header)
        self.assertEqual(len(configs), 3 * 2 * len(header["controllers"]) * 20)
        self.assertEqual((configs[0].scenario_id, configs[0].controller.type), ("grid-jam", "predictive"))

    def test_unknown_driving_model(self):
        with self.assertRaisesRegex(ValueError, "car_following must be one of"):
            load_scenario("varied", car_following="Wiedemann")
        self.assertEqual(load_scenario("varied").car_following, "Krauss")
        self.assertEqual(load_scenario("varied", car_following="IDM").car_following, "IDM")


class Runs(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp())
        self.header = make_header(False, "abc", ["varied"], controllers=["fixed_time", "predictive"], seed_list=[2001, 2002],
                                  duration_s=60)
        self.simulated = []

    def fake(self, config, final):
        self.simulated.append((config.car_following, config.controller.type, config.seed))
        delay = {"Krauss": 100, "IDM": 105}[config.car_following] + config.seed % 10 + (0 if config.controller.type == "predictive" else 20)
        return run(config.scenario_id, config.car_following, config.controller.type, config.seed, delay)

    def test_an_interrupted_experiment_continues_without_repeating_runs(self):
        stop_after = 3

        def breaks(config, final):
            if len(self.simulated) == stop_after:
                raise KeyboardInterrupt
            return self.fake(config, final)
        with self.assertRaises(KeyboardInterrupt):
            run_experiment(self.directory, self.header, one=breaks)
        self.assertEqual(len(read_runs(self.directory)), 3)
        with (self.directory / "runs.jsonl").open("a", encoding="utf-8") as file:
            file.write('{"scenario_id": "varied", "car_')           # cut off while writing
        first = list(self.simulated)
        runs = run_experiment(self.directory, self.header, one=self.fake)
        self.assertEqual(len(runs), 8)
        self.assertEqual(len(self.simulated), 8, "each run simulated once")
        self.assertEqual(len(set(self.simulated)), 8)
        self.assertTrue(set(first).isdisjoint(self.simulated[3:]))
        self.assertEqual(len(read_runs(self.directory)), 8)
        summary = write_report(self.directory)
        self.assertEqual(summary["results"]["varied"]["Krauss"]["subject_vs"]["fixed_time"]["mean_s"], -20.0)
        self.assertTrue((self.directory / "report.md").exists())
        self.assertEqual(sorted(p.name for p in (self.directory / "charts").iterdir()), ["varied-delay.svg", "varied-paired.svg"])
        self.assertEqual(json.loads((self.directory / "summary.json").read_text())["commit"], "abc")
        # Nothing new to simulate, and the report can be rebuilt on its own.
        run_experiment(self.directory, self.header, one=self.fake)
        self.assertEqual(len(self.simulated), 8)
        self.assertEqual(experiment.main(["report", "--from", str(self.directory)]), 0)

    def test_another_experiment_in_the_same_directory_is_refused(self):
        run_experiment(self.directory, self.header, one=self.fake)
        other = dict(self.header, commit="def")
        with self.assertRaisesRegex(ValueError, "differs in commit"):
            run_experiment(self.directory, other, one=self.fake)

    def test_a_report_needs_every_run(self):
        with self.assertRaises(KeyboardInterrupt):
            run_experiment(self.directory, self.header, one=lambda c, f: (_ for _ in ()).throw(KeyboardInterrupt))
        with self.assertRaisesRegex(ValueError, "8 of 8 runs are missing"):
            write_report(self.directory)

    def test_a_forecast_report_is_kept_with_the_experiment(self):
        run_experiment(self.directory, self.header, one=self.fake)
        forecast = self.directory / "f.json"
        group = {"horizons_s": {"60": {"mean_arrivals": 7, "inside_range_percent": 80, "mae": {"model": 1, "average_5min": 2, "last_period": 3}}}}
        forecast.write_text(json.dumps({"model_version": "m", "trained_on_scenarios": ["varied"], "teleports": 0, "colliding_vehicles": 0,
                                        "scores": {"groups": {"all": group}}, "not_trained_on": {}}))
        write_report(self.directory, forecast)
        forecast.unlink()
        summary = write_report(self.directory)                # uses the stored copy
        self.assertEqual(summary["forecast_final_test"], "forecast_final_test.json")
        self.assertIn("## Forecast: final test", (self.directory / "report.md").read_text(encoding="utf-8"))


class CommandLine(unittest.TestCase):
    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = experiment.main([str(a) for a in args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue() + err.getvalue()

    def test_the_final_run_needs_a_confirmation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(experiment, "run_experiment") as never:
            code, output = self.call("run", "--final", "--output", directory)
            self.assertEqual(code, 2)
            self.assertIn("--this-is-the-final-comparison", output)
            code, output = self.call("run", "--final", "--this-is-the-final-comparison", "--seeds", 9001, "--output", directory)
            self.assertEqual(code, 2)
            never.assert_not_called()

    def test_the_final_run_needs_a_committed_tree(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(experiment, "run_experiment") as never, \
                patch.object(experiment, "git_state", return_value=("abc", False)):
            code, output = self.call("run", "--final", "--this-is-the-final-comparison", "--output", directory)
        self.assertEqual(code, 1)
        self.assertIn("committed working tree", output)
        never.assert_not_called()


def sumo_available():
    from traffic_simulation.backend import binary
    try:
        binary("sumo")
        binary("netconvert")
    except FileNotFoundError:
        return False
    return importlib.util.find_spec("traci") is not None


@unittest.skipUnless(sumo_available(), "SUMO is not installed")
class DrivingModelInSumo(unittest.TestCase):
    def test_krauss_starts_sumo_as_before_and_idm_differs(self):
        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.runner import Runner
        commands, results = {}, {}
        for model in ("Krauss", "IDM"):
            config = load_scenario("varied", seed=2001, duration=300, car_following=model)
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                backend = TraCIBackend(directory)
                runner = Runner(config, backend, lambda row: None)
                try:
                    runner.start()
                    commands[model] = backend.metadata["command"]
                    self.assertEqual(backend.metadata["car_following"], model)
                finally:
                    runner.stop()
            results[model] = run_once(config)
            self.assertEqual(results[model]["car_following"], model)
            self.assertEqual((results[model]["teleports"], results[model]["collisions"]), (0, 0))
        self.assertNotIn("--carfollow.model", commands["Krauss"])
        self.assertEqual(commands["IDM"][-2:], ["--carfollow.model", "IDM"])
        def fixed(command):            # without the run directory and the TraCI port, which change from run to run
            return [part for i, part in enumerate(command) if i == 0 or command[i - 1] not in ("-c", "--remote-port")]
        self.assertEqual(fixed(commands["Krauss"]), fixed(commands["IDM"][:-2]))
        self.assertEqual(results["Krauss"]["vehicles"], results["IDM"]["vehicles"], "the same cars")
        self.assertNotEqual(results["Krauss"]["mean_delay_s"], results["IDM"]["mean_delay_s"])

    def test_only_the_final_comparison_runs_predictive_on_test_seeds(self):
        """Seed 7001 stands in for a test seed, which no test may simulate."""
        with patch.dict(seed_split.SPLITS, {"test": range(7001, 7003)}):
            config = load_scenario("varied", seed=7001, duration=60, controller_type="predictive")
            with self.assertRaises(HeldOutSeedError):
                experiment.simulate(config, final=False)
            result = experiment.simulate(config, final=True)
        self.assertEqual((result["scenario_id"], result["seed"], result["controller"]), ("varied", 7001, "predictive"))
        self.assertIsNotNone(result["decision_ms"])


if __name__ == "__main__":
    unittest.main()
