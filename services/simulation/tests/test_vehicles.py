"""Vehicle and driver mix (decision 0015, change 10)."""
from collections import Counter
from dataclasses import replace
import importlib.util
import math
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation.scenario import demand_document, load_scenario, write_routes
from traffic_simulation.seeds import seeds
from traffic_simulation.vehicles import CAR, TYPES, assign_types, check_shares, check_time_gaps, draw_shares


def route_file(config) -> ET.Element:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "demand.rou.xml"
        write_routes(config, path)
        return ET.parse(path).getroot()


def trips(config) -> list[tuple]:
    """Everything about the vehicles except their type."""
    return [(v.get("id"), v.get("depart"), v.find("route").get("edges"), v.get("departPos"))
            for v in route_file(config).iter("vehicle")]


class Shares(unittest.TestCase):
    ranges = load_scenario("varied").vehicle_shares

    def test_varied_uses_the_decided_ranges(self):
        self.assertEqual(self.ranges, {"truck": (0.04, 0.12), "bus": (0.01, 0.03),
                                       "cautious": (0.1, 0.3), "quick": (0.1, 0.3)})
        for name in ("low", "medium", "high"):
            self.assertIsNone(load_scenario(name).vehicle_shares)

    def test_draws_stay_in_range_vary_and_repeat(self):
        drawn = [draw_shares(self.ranges, seed) for seed in range(200)]
        for shares in drawn:
            for name, (low, high) in self.ranges.items():
                self.assertTrue(low <= shares[name] <= high)
        for name, (low, high) in self.ranges.items():
            values = [shares[name] for shares in drawn]
            self.assertGreater(max(values) - min(values), 0.9 * (high - low))
        self.assertEqual(drawn[7], draw_shares(self.ranges, 7))

    def test_each_share_has_its_own_stream(self):
        fewer = {name: value for name, value in self.ranges.items() if name != "truck"}
        full = draw_shares(self.ranges, 1001)
        self.assertEqual(draw_shares(fewer, 1001), {name: share for name, share in full.items() if name != "truck"})

    def test_assignment_by_hand(self):
        self.assertEqual(assign_types({}, 1, 3), [CAR] * 3)
        self.assertEqual(assign_types({"truck": 1.0}, 1, 3), ["truck"] * 3)
        self.assertEqual(set(assign_types({"truck": 0.5, "bus": 0.5}, 1, 200)), {"truck", "bus"})

    def test_types_in_the_route_file_match_the_drawn_shares(self):
        for seed in seeds("train")[:5]:
            config = load_scenario("varied", seed=seed)
            root, shares = route_file(config), draw_shares(config.vehicle_shares, seed)
            kinds = Counter(v.get("type") for v in root.iter("vehicle") if not v.get("id").startswith("incident"))
            total = kinds.total()
            for name, share in [*shares.items(), (CAR, 1 - sum(shares.values()))]:
                with self.subTest(seed=seed, type=name):
                    spread = math.sqrt(total * share * (1 - share))
                    self.assertLess(abs(kinds[name] - total * share), 4 * spread)
            self.assertEqual({t.get("id") for t in root.iter("vType")}, set(TYPES))
            self.assertEqual(demand_document(config)["vehicles_by_type"], dict(kinds))
            self.assertEqual(demand_document(config)["vehicle_shares"], shares)

    def test_only_the_types_change(self):
        """Same vehicles, times, routes and incidents as without the mix, for every training seed."""
        incidents = 0
        for seed in seeds("train"):
            config = load_scenario("varied", seed=seed)
            mixed = trips(config)
            self.assertEqual(mixed, trips(replace(config, vehicle_shares=None)), seed)
            incidents += sum(1 for trip in mixed if trip[0].startswith("incident"))
        self.assertGreater(incidents, 0)

    def test_the_broken_down_car_stays_a_car(self):
        config = load_scenario("varied", seed=1007)
        everything_a_truck = replace(config, vehicle_shares={"truck": (1.0, 1.0)})
        kinds = {v.get("id"): v.get("type") for v in route_file(everything_a_truck).iter("vehicle")}
        self.assertEqual(kinds.pop("incident0"), CAR)
        self.assertEqual(set(kinds.values()), {"truck"})

    def test_invalid_shares_are_rejected(self):
        for label, shares in {
            "unknown type": {"tram": (0.1, 0.2)}, "car is the rest": {CAR: (0.5, 0.6)}, "reversed": {"bus": (0.3, 0.1)},
            "negative": {"bus": (-0.1, 0.1)}, "above one": {"bus": (0.5, 1.1)}, "single number": {"bus": 0.1},
            "text": {"bus": ("a", "b")}, "not a number": {"bus": (0.1, float("nan"))}, "empty": {}, "a list": [0.1],
            "together above one": {"bus": (0.1, 0.6), "truck": (0.1, 0.5)},
        }.items():
            with self.subTest(label), self.assertRaises(ValueError):
                check_shares(shares)
        with self.assertRaisesRegex(ValueError, "needs a demand.profile"):
            replace(load_scenario("medium"), vehicle_shares={"bus": (0.1, 0.1)})

    def test_time_gaps_shorter_than_a_step_are_rejected(self):
        check_time_gaps(TYPES, 1.0)
        with self.assertRaisesRegex(ValueError, "shorter than the 1 s"):
            check_time_gaps(["hasty"], 1.0, {"hasty": {"tau": "0.8"}})
        with self.assertRaisesRegex(ValueError, "'car' keeps a 1 s gap"):      # SUMO's default gap
            load_scenario("varied", step_length=1.25, duration=3600)


class SensorPosition(unittest.TestCase):
    def test_no_vehicle_is_inserted_on_top_of_the_advance_sensor(self):
        from traffic_simulation.sensors import ADVANCE_OFFSET_M
        # SUMO puts the front of a new vehicle 0.1 m further than its length.
        self.assertLess(max(float(t["length"]) for t in TYPES.values()) + 0.1, ADVANCE_OFFSET_M)


class SumoCheck(unittest.TestCase):
    def test_a_mixed_jammed_run_has_no_collisions_and_every_type_drives(self):
        from traffic_simulation.backend import TraCIBackend, binary
        from traffic_simulation.observations import validator
        from traffic_simulation.runner import Runner
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None or importlib.util.find_spec("jsonschema") is None:
            self.skipTest("Install simulation dependencies")
        config = load_scenario("varied", duration=600)
        config = replace(config, demand_profile=replace(config.demand_profile, base_vph_per_entry=(500, 600)))
        kinds, longest, summaries = {}, 0, []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as directory:
                backend = TraCIBackend(directory)

                def watch(runner, data, *rest):
                    nonlocal longest
                    longest = max([longest, *(lane["queue_length_vehicles"] for lane in data["lanes"].values())])
                    if backend.connection is not None:
                        kinds.update({v: backend.connection.vehicle.getTypeID(v) for v in data["departed"]
                                      if v not in data["arrived"]})
                runner = Runner(config, backend, validator(), run_id="00000000-0000-4000-8000-000000000001", after_step=watch)
                try:
                    runner.start()
                    while runner.state == "running":
                        runner.step()
                finally:
                    runner.stop()
                self.assertEqual(backend.jam_spacing_m, 7.5)           # storage is counted in cars
            self.assertEqual(runner.state, "completed", runner.error)
            summaries.append(runner.summary())
        self.assertEqual(summaries[0], summaries[1])                   # same seed, same result
        self.assertEqual((summaries[0]["colliding_vehicles"], summaries[0]["teleports_started"]), (0, 0))
        self.assertGreater(longest, 16, "the check must cover dense traffic")
        self.assertEqual(set(kinds.values()), set(TYPES))


if __name__ == "__main__":
    unittest.main()
