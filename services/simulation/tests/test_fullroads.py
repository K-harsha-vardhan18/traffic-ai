"""Full roads between junctions (decision 0022): the measure by hand, and in SUMO."""
import importlib.util
import tempfile
import unittest

from traffic_simulation.fullroads import FullRoads

# J1 sends W straight into M (and N into M and out of the network); J2 sends M out of the network.
FACTS = {"J1": {"movements": [{"lane_id": "W", "exit_lane_id": "M", "share": 1.0},
                              {"lane_id": "N", "exit_lane_id": "M", "share": 0.5},
                              {"lane_id": "N", "exit_lane_id": "out", "share": 0.5},
                              {"lane_id": "W", "exit_lane_id": "M", "share": 0.0}]},
         "J2": {"movements": [{"lane_id": "M", "exit_lane_id": "east", "share": 1.0}]}}
LANES = {"W": "J1", "N": "J1", "M": "J2"}


def lanes(extent_m, queues, cars=10):
    """M is 100 m long; W and N are 200 m and never full here."""
    result = {lane: {"length_m": 200.0, "queue_extent_m": 0.0, "vehicle_count": 0, "queue_length_vehicles": queues.get(lane, 0)}
              for lane in ("W", "N")}
    result["M"] = {"length_m": 100.0, "queue_extent_m": extent_m, "vehicle_count": cars, "queue_length_vehicles": queues.get("M", 0)}
    return result


class ByHand(unittest.TestCase):
    def test_green_into_a_full_road(self):
        watch = FullRoads(FACTS, LANES, jam_spacing_m=7.5, step_length_s=0.5)
        self.assertEqual(watch.between, ["M"])
        steps = [
            (lanes(92.4, {"W": 3, "N": 2}), "GGGr", 0),    # 7.6 m free: not full
            (lanes(92.6, {"W": 3, "N": 2}, 11), "GGGr", 2),  # full: W and N have green and waiting cars
            (lanes(95.0, {"W": 3}), "GrGr", 1),             # N red; W counts once, though two of its movements lead to M
            (lanes(95.0, {"N": 4}), "rrrG", 0),             # the unused movement does not count
            (lanes(95.0, {"W": 0, "N": 1}, 12), "GgGr", 1), # W has no waiting car; N has, and green for giving way
            (lanes(50.0, {"W": 5}), "GGGr", 0),             # free again
            (lanes(100.0, {"W": 5}, 9), "GGGr", 1),         # full a second time
        ]
        lanes_counted = 0
        for values, state, expected in steps:
            watch.add_step(values, {"J1": state, "J2": "G"})
            lanes_counted += expected
        self.assertEqual(watch.green_into_full_s, 0.5 * lanes_counted)
        self.assertEqual(watch.full_s, {"M": 0.5 * 5})
        self.assertEqual(watch.green_into_s, {"M": 0.5 * 5})
        self.assertEqual(watch.cars_when_full, {"W": [], "N": [], "M": [11, 9]})
        self.assertEqual(watch.document()["green_into_full_road_s"], 2.5)

    def test_limits(self):
        for spacing, step in ((0, 1), (7.5, 0)):
            with self.assertRaises(ValueError):
                FullRoads(FACTS, LANES, spacing, step)


class InSumo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if importlib.util.find_spec("traci") is None:
            raise unittest.SkipTest("Install simulation dependencies")
        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.runner import Runner
        from traffic_simulation.scenario import load_scenario
        cls.TraCIBackend, cls.Runner, cls.load_scenario = TraCIBackend, Runner, staticmethod(load_scenario)

    def test_fixed_signals_on_high_feed_full_roads(self):
        config = self.load_scenario("high", seed=1001, duration=400)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            backend = self.TraCIBackend(directory)
            runner = self.Runner(config, backend, lambda row: None)
            try:
                runner.start()
                watch = FullRoads.from_backend(backend, config.step_length)
                runner.after_step = watch.after_step
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
        self.assertEqual(set(watch.between), {lane for lane in backend.lanes if lane.startswith("J")})
        self.assertGreater(watch.green_into_full_s, 0)
        filled = [cars for lane in watch.between for cars in watch.cars_when_full[lane]]
        self.assertTrue(filled and all(10 <= cars <= 38 for cars in filled), filled)


if __name__ == "__main__":
    unittest.main()
