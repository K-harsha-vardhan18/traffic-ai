"""Comparing and tuning controllers on the same traffic (decision 0020)."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation import compare
from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.compare import main, mean_and_interval, run_once, summarize, table, trip_statistics
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import load_scenario, scheduled_vehicles
from traffic_simulation.seeds import HeldOutSeedError
from traffic_simulation.tune import combinations, tune


def run(controller, seed, delay, vehicles=100, **other):
    return {"controller": controller, "seed": seed, "mean_delay_s": delay, "vehicles": vehicles, "finished": 90, "mean_stops": 2.0,
            "longest_wait_s": 50.0, "spillbacks_between_junctions": 1, "teleports": 0, "collisions": 0} | other


class Statistics(unittest.TestCase):
    def test_trips_by_hand(self):
        trip = '<tripinfo id="{}" arrival="{}" timeLoss="{}" departDelay="{}" waitingTime="{}" waitingCount="{}"/>'
        rows = [trip.format("v0", 100, 10, 0, 5, 1), trip.format("v1", -1, 40, 20, 30, 3),      # still driving
                trip.format("v2", -1, 0, 70, 0, 0),                                             # never got in
                trip.format("incident0", 400, 300, 0, 300, 1)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "t.xml"
            path.write_text(f"<tripinfos>{''.join(rows)}</tripinfos>", encoding="utf-8")
            result = trip_statistics(path)
            path.write_text("<tripinfos/>", encoding="utf-8")
            with self.assertRaises(ValueError):
                trip_statistics(path)
        self.assertEqual((result["vehicles"], result["finished"], result["longest_wait_s"]), (3, 1, 70))
        self.assertAlmostEqual(result["mean_delay_s"], (10 + 60 + 70) / 3)
        self.assertAlmostEqual(result["mean_stops"], 4 / 3)

    def test_interval_by_hand(self):
        self.assertEqual(mean_and_interval([4]), (4, None))
        mean, width = mean_and_interval([1, 2, 3, 4, 5])            # deviation 1.5811, t(4) = 2.776
        self.assertEqual(mean, 3)
        self.assertAlmostEqual(width, 2.776 * 1.5811388 / 5 ** .5, places=5)
        self.assertAlmostEqual(mean_and_interval([0, 1] * 50)[1], 1.96 * 0.50252 / 10, places=4)

    def test_differences_are_per_seed(self):
        rows = summarize([run("fixed_time", 1, 100), run("fixed_time", 2, 200), run("webster", 2, 190), run("webster", 1, 90),
                          run("reactive", 1, 60), run("reactive", 2, 210, longest_wait_s=80.0)])
        self.assertEqual([row["controller"] for row in rows], ["reactive", "webster", "fixed_time"])    # best first
        reactive, webster, fixed = rows
        # Exactly 10 s better on both seeds, although the seeds themselves differ by 100 s.
        self.assertEqual((webster["change_to_fixed_time_s"], webster["change_interval_s"], webster["better_than_fixed_time_on_seeds"]), (-10, 0, 2))
        self.assertEqual((reactive["change_to_fixed_time_s"], reactive["better_than_fixed_time_on_seeds"], reactive["longest_wait_s"]), (-15, 1, 80))
        self.assertGreater(reactive["change_interval_s"], 15)
        self.assertNotIn("change_to_fixed_time_s", fixed)
        self.assertEqual(len(table(rows).splitlines()), 4)

    def test_unfair_comparisons_are_refused(self):
        for runs in ([run("a", 1, 5), run("b", 2, 5)], [run("a", 1, 5), run("a", 1, 5)], [run("a", 1, 5), run("b", 1, 5, vehicles=99)]):
            with self.assertRaises(ValueError):
                summarize(runs)


class Seeds(unittest.TestCase):
    def test_comparing_refuses_test_seeds(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as errors:
            output = Path(directory) / "out"
            for seed in ("9001", "42"):
                self.assertEqual(main(["--output", str(output), "--seeds", "2001", seed]), 1)
            self.assertFalse(output.exists())
            self.assertIn("9001", errors.getvalue())
        with self.assertRaises(HeldOutSeedError):
            run_once(load_scenario("varied", seed=9001))
        with self.assertRaises(HeldOutSeedError):
            compare.run_all([load_scenario("varied", seed=1001), load_scenario("varied", seed=9001)])

    def test_tuning_accepts_tuning_seeds_only(self):
        for chosen in ([1001], [2001, 9001], [42], []):
            with self.subTest(chosen), self.assertRaises(HeldOutSeedError):
                tune(chosen)

    def test_combinations(self):
        self.assertEqual(combinations({"a": (1, 2), "b": (3, 4)}), [{"a": 1, "b": 3}, {"a": 1, "b": 4}, {"a": 2, "b": 3}, {"a": 2, "b": 4}])


class SumoCheck(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def test_delay_agrees_with_sumos_vehicle_positions(self):
        """Recalculated from every vehicle's speed in every second, which SUMO writes to another file."""
        config = load_scenario("medium", seed=1001, duration=300, controller_type="reactive")
        with tempfile.TemporaryDirectory() as directory:
            runner = Runner(config, TraCIBackend(directory, tripinfo_output=True, unfinished_trips=True, fcd_output=True), lambda row: None)
            runner.start()
            while runner.state == "running":
                runner.step()
            ours = trip_statistics(Path(directory) / "tripinfo.xml")
            standing, entered = {}, set()
            for step in ET.parse(Path(directory) / "fcd.xml").getroot():
                for vehicle in step:
                    entered.add(vehicle.get("id"))
                    if float(vehicle.get("speed")) < 0.1:
                        standing[vehicle.get("id")] = standing.get(vehicle.get("id"), 0) + 1
            trips = {t.get("id"): t.attrib for t in ET.parse(Path(directory) / "tripinfo.xml").getroot()}
        planned = scheduled_vehicles(config)
        self.assertEqual(ours["vehicles"], len(planned))                    # every planned car counts, also those outside
        self.assertLess(len(entered), len(planned))
        for name in entered:
            # SUMO's waiting time, second by second; its first second can fall between two files.
            self.assertAlmostEqual(float(trips[name]["waitingTime"]), standing.get(name, 0), delta=1.01, msg=name)
            self.assertGreaterEqual(float(trips[name]["timeLoss"]) + 1.01, standing.get(name, 0))
        for name in set(trips) - entered:                                   # outside from its planned time to the end
            self.assertAlmostEqual(float(trips[name]["departDelay"]), 300 - planned[int(name[1:])][0], delta=1.01)

    def test_same_result_twice_and_a_small_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            arguments = ["--output", str(output), "--seeds", "1001", "1002", "--duration", "120", "--workers", "1",
                         "--scenario", "medium", "--controllers", "fixed_time", "actuated"]
            with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(arguments), 0)
                self.assertEqual(main(arguments), 1)                        # never overwrites
            document = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
        self.assertEqual((document["seeds"], len(document["runs"]), len(document["summary"])), ([1001, 1002], 4, 2))
        self.assertIn("actuated", printed.getvalue())
        again = run_once(load_scenario("medium", seed=1001, duration=120))
        self.assertEqual(again, next(r for r in document["runs"] if (r["seed"], r["controller"]) == (1001, "fixed_time")))

    def test_tuning_keeps_the_best(self):
        document = tune([2001], duration=120, scenario="medium", grid={"webster": {"traffic_factor": (0.1, 1.0)}})
        tried = document["tried"]["webster"]
        self.assertEqual(document["settings"]["webster"], min(tried, key=lambda r: r["mean_delay_s"])["settings"])
        self.assertEqual({row["controller"] for row in document["tuning_scores"]}, {"webster", "fixed_time"})


if __name__ == "__main__":
    unittest.main()
