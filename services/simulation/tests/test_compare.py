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
from traffic_simulation.compare import (
    RedWatch, entry_roads, main, mean_and_interval, road_table, run_once, summarize, table, trip_statistics)
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import load_scenario, scheduled_vehicles
from traffic_simulation.seeds import HeldOutSeedError
from traffic_simulation.tune import combinations, tune


def run(controller, seed, delay, vehicles=100, **other):
    return {"controller": controller, "seed": seed, "mean_delay_s": delay, "vehicles": vehicles, "finished": 90, "mean_stops": 2.0,
            "longest_wait_s": 50.0, "long_waits": 2, "longest_red_s": 40.0, "longest_red_by_road_s": {"A_J1": 40.0, "J2_J1": 30.0},
            "roads": {"A_J1": {"vehicles": vehicles, "mean_delay_s": delay, "longest_wait_s": 50.0, "long_waits": 2}}, "spillbacks_between_junctions": 1,
            "green_into_full_road_s": 30.0, "blocked_between_junctions_s": 20.0, "blocked_entries_s": 100.0, "passed_on_spillbacks": 1,
            "longest_chain_roads": 2, "simulated_s": 3600.0, "controller_fallbacks": 0, "teleports": 0, "collisions": 0} | other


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

    def test_figures_per_road_by_hand(self):
        trip = '<tripinfo id="{}" arrival="1" timeLoss="{}" departDelay="{}" waitingTime="{}" waitingCount="0"/>'
        route = '<vehicle id="{}"><route edges="{}"/></vehicle>'
        with tempfile.TemporaryDirectory() as directory:
            trips, routes = Path(directory) / "t.xml", Path(directory) / "r.xml"
            trips.write_text("<t>" + trip.format("v0", 400, 10, 290) + trip.format("v1", 20, 0, 301) + trip.format("v2", 30, 0, 5) + "</t>", encoding="utf-8")
            routes.write_text("<r>" + route.format("v0", "N1_J1 J1_J2") + route.format("v1", "N1_J1 J1_S1") + route.format("v2", "W_J1 J1_J2") + "</r>", encoding="utf-8")
            roads = entry_roads(routes)
            result = trip_statistics(trips, roads)
        self.assertEqual(roads, {"v0": "N1_J1", "v1": "N1_J1", "v2": "W_J1"})
        self.assertEqual(result["long_waits"], 1)                           # exactly 300 s is not over 5 minutes
        self.assertEqual(result["roads"], {"N1_J1": {"vehicles": 2, "mean_delay_s": 215, "longest_wait_s": 301, "long_waits": 1},
                                           "W_J1": {"vehicles": 1, "mean_delay_s": 30, "longest_wait_s": 5, "long_waits": 0}})

    def test_longest_red_by_hand(self):
        watch = RedWatch({"J1": ["A_J1_0", "A_J1_0", "B_J1_0"]})
        # second: state, vehicles standing on A and B
        for second, (state, a, b) in enumerate([("rrG", 0, 0), ("rrG", 1, 0), ("rry", 0, 1), ("rrr", 2, 1), ("Grr", 2, 1), ("rrr", 0, 0)], start=1):
            watch.add_step(second, {"J1": state}, {"A_J1_0": a, "B_J1_0": b})
        # A: from second 2 until green in second 5, also while its car only creeps. B: yellow counts as red.
        self.assertEqual(watch.longest_s, {"A_J1": 3, "B_J1": 4})

    def test_fairness_is_reported_for_every_controller(self):
        rows = summarize([run("fixed_time", 1, 100), run("fixed_time", 2, 200, vehicles=300, longest_red_s=70.0, longest_red_by_road_s={"A_J1": 5.0, "J2_J1": 70.0}),
                          run("webster", 1, 10), run("webster", 2, 20, vehicles=300)])
        for row in rows:
            self.assertEqual((row["long_waits_percent"], set(row["roads"])), (1.0, {"A_J1", "J2_J1"}))
        fixed = rows[1]
        self.assertEqual(fixed["longest_red_s"], 70)
        self.assertEqual(fixed["roads"], {"A_J1": {"longest_red_s": 40, "mean_delay_s": 175, "longest_wait_s": 50, "long_waits_percent": 1.0},
                                          "J2_J1": {"longest_red_s": 70}})
        self.assertIn("175 (50)", road_table(rows))
        self.assertNotIn("J2_J1", road_table(rows))                         # nobody enters there

    def test_green_into_a_full_road_is_per_hour(self):
        rows = summarize([run("fixed_time", 1, 100, green_into_full_road_s=50.0, simulated_s=600.0), run("fixed_time", 2, 100),
                          run("webster", 1, 90, green_into_full_road_s=0.0, simulated_s=600.0), run("webster", 2, 90, green_into_full_road_s=0.0)])
        # (50 + 30) lane-seconds in 4200 s
        self.assertEqual({row["controller"]: row["green_into_full_road_per_hour_s"] for row in rows}, {"fixed_time": 68.6, "webster": 0.0})
        self.assertIn("full-road green", table(rows))

    def test_how_jams_spread_is_reported(self):
        """Decision 0025: blocked time per hour, passed-on spillbacks added up, the longest chain over all seeds."""
        rows = summarize([run("fixed_time", 1, 100, blocked_between_junctions_s=70.0, simulated_s=600.0, passed_on_spillbacks=4, longest_chain_roads=5),
                          run("fixed_time", 2, 100), run("webster", 1, 90, simulated_s=600.0), run("webster", 2, 90, blocked_entries_s=0.0)])
        figures = {row["controller"]: (row["blocked_between_junctions_per_hour_s"], row["blocked_entries_per_hour_s"], row["passed_on_spillbacks"],
                                       row["longest_chain_roads"]) for row in rows}
        # fixed_time: (70 + 20) and (100 + 100) lane-seconds in 4200 s; webster: (20 + 20) and (100 + 0)
        self.assertEqual(figures, {"fixed_time": (77.1, 171.4, 5, 5), "webster": (34.3, 85.7, 2, 2)})
        self.assertIn("passed on", table(rows))
        self.assertIn("chain", table(rows))

    def test_fallbacks_are_added_up(self):
        """Decision 0023: decisions that failed and left the signals on their own program."""
        rows = summarize([run("fixed_time", 1, 100), run("fixed_time", 2, 100),
                          run("predictive", 1, 90, controller_fallbacks=3), run("predictive", 2, 90, controller_fallbacks=1)])
        self.assertEqual({row["controller"]: row["controller_fallbacks"] for row in rows}, {"fixed_time": 0, "predictive": 4})
        self.assertIn("fallbacks", table(rows))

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
        for entry in document["runs"]:
            self.assertEqual(sum(road["vehicles"] for road in entry["roads"].values()), entry["vehicles"])
            self.assertEqual(len(entry["roads"]), 8)
            self.assertTrue(5 < entry["longest_red_s"] <= 70)
            self.assertEqual(entry["passed_on_spillbacks"] > 0, entry["longest_chain_roads"] > 1)
            self.assertGreaterEqual(entry["blocked_between_junctions_s"], 0)
        again = run_once(load_scenario("medium", seed=1001, duration=120))
        self.assertEqual(again, next(r for r in document["runs"] if (r["seed"], r["controller"]) == (1001, "fixed_time")))

    def test_tuning_keeps_the_best(self):
        document = tune([2001], duration=120, scenario="medium", grid={"webster": {"traffic_factor": (0.1, 1.0)}})
        tried = document["tried"]["webster"]
        self.assertEqual(document["settings"]["webster"], min(tried, key=lambda r: r["mean_delay_s"])["settings"])
        self.assertEqual({row["controller"] for row in document["tuning_scores"]}, {"webster", "fixed_time"})


if __name__ == "__main__":
    unittest.main()
