"""Random, time-varying scenarios and the seed split (decision 0012, plan step 16a)."""
import copy
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

from traffic_simulation.demand import Demand, Peak, Surge, parse_profile
from traffic_simulation.network import NetworkSpec
from traffic_simulation.scenario import (
    SCENARIO_DIR, demand_document, drawn_demand, load_scenario, parse_scenario, write_routes)
from traffic_simulation.seeds import SPLITS, seeds, split_of

VARIED = yaml.safe_load((SCENARIO_DIR / "varied.yaml").read_text(encoding="utf-8"))
PROFILE = VARIED["demand"]["profile"]
FIXED_HASHES = {
    "low": "92ee7625c9cdc7349e143fc1a644e5e2bb9269733d48c27663cca29744c6c3b7",
    "medium": "176f788a300e6132d4ec174982bf8ac7527958896d5a6e60756e1eab96f5b4d8",
    "high": "271a4bb1a74aba3ce3778fd5d1a562cc62bad50bfed02a4563e333e105fa0761",
}
VARIED_1001_HASH = "a58b09e6658c9ea5b219096a5ddadb9145442986e4c86b7b74356428dad34a6f"
VARIED_1001_CARS_ONLY_HASH = "7a09bf48cd9bd932e6b0a7341139cbaff3dbc1fb3678ef246662b140c1bd0985"       # from before decision 0015


def routes_file(config) -> bytes:
    """The generated route file, with \\n line ends on every platform."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "demand.rou.xml"
        write_routes(config, path)
        return path.read_bytes().replace(b"\r\n", b"\n")


def departures(config) -> list[tuple[float, str]]:
    """(time, entry road) of every ordinary vehicle, read back from the generated route file."""
    return [(float(v.get("depart")), v.find("route").get("edges").split()[0])
            for v in ET.fromstring(routes_file(config)).iter("vehicle") if not v.get("id").startswith("incident")]


class SeedSplit(unittest.TestCase):
    def test_splits_are_disjoint_and_sized_as_decided(self):
        self.assertEqual({name: len(seeds(name)) for name in SPLITS}, {"train": 30, "tuning": 10, "test": 20, "game": 999})
        everything = [seed for name in SPLITS for seed in seeds(name)]
        self.assertEqual(len(everything), len(set(everything)))

    def test_split_of(self):
        cases = {1001: "train", 1030: "train", 2010: "tuning", 9001: "test", 9020: "test", 5001: "game", 5999: "game", 5000: "unassigned",
                 1000: "unassigned", 1031: "unassigned", 9021: "unassigned", 42: "unassigned"}
        self.assertEqual({seed: split_of(seed) for seed in cases}, cases)
        with self.assertRaises(ValueError):
            seeds("validation")


class RateByHand(unittest.TestCase):
    """Base 100 veh/h; peak x2 centred at 1000 s, 400 s wide; surges x1.5 (1000-1100) and x3 (1050-1060)."""
    demand = Demand({"W_J1": 100.0, "E_J3": 200.0}, Peak(2.0, 1000.0, 400.0),
                    (Surge("W_J1", 1.5, 1000, 1100), Surge("W_J1", 3.0, 1050, 1060)))

    def test_peak_shape(self):
        # Raised cosine: full at the centre, half way up at a quarter of the width, zero at the edges.
        for time, expected in [(0, 200), (800, 200), (900, 300), (1000, 400), (1100, 300), (1200, 200)]:
            self.assertAlmostEqual(self.demand.rate_vph("E_J3", time), expected, msg=str(time))

    def test_surges_hit_one_entry_and_overlaps_take_the_larger_factor(self):
        self.assertAlmostEqual(self.demand.rate_vph("W_J1", 1000), 100 * 2 * 1.5)
        peak_at_1050 = 1 + (1 + math.cos(math.pi * 0.25)) / 2
        self.assertAlmostEqual(self.demand.rate_vph("W_J1", 1050), 100 * peak_at_1050 * 3)
        self.assertAlmostEqual(self.demand.rate_vph("E_J3", 1050), 200 * peak_at_1050)
        self.assertAlmostEqual(self.demand.rate_vph("W_J1", 1100), 150)          # the surge has just ended


class GeneratedRoutes(unittest.TestCase):
    def test_fixed_scenarios_are_unchanged(self):
        # Hashes of the route files from before decision 0012.
        for name, digest in FIXED_HASHES.items():
            with self.subTest(name):
                self.assertEqual(hashlib.sha256(routes_file(load_scenario(name))).hexdigest(), digest)

    def test_same_seed_same_file_different_seed_different_file(self):
        files = {seed: routes_file(load_scenario("varied", seed=seed)) for seed in seeds("train")[:5]}
        self.assertEqual(len(set(files.values())), 5)
        self.assertEqual(files[1001], routes_file(load_scenario("varied", seed=1001)))
        # A fixed hash, so Windows and the Linux image are known to generate the same scenario.
        self.assertEqual(hashlib.sha256(files[1001]).hexdigest(), VARIED_1001_HASH)
        cars_only = routes_file(replace(load_scenario("varied", seed=1001), vehicle_shares=None))
        self.assertEqual(hashlib.sha256(cars_only).hexdigest(), VARIED_1001_CARS_ONLY_HASH)

    def test_arrivals_follow_the_expected_rate(self):
        for seed in seeds("train")[:5]:
            config = load_scenario("varied", seed=seed)
            rates = demand_document(config)["expected_rate"]["entries_vph"]
            counts = {entry: [0] * 60 for entry in rates}
            for time, entry in departures(config):
                counts[entry][int(time // 60)] += 1
            # Pearson's statistic over 8 entries x 60 minutes; mean 480 for Poisson arrivals at
            # exactly these rates, with standard deviation sqrt(sum(2 + 1/mean)).
            means = [(counts[e][m], rates[e][m] / 60) for e in rates for m in range(60)]
            statistic = sum((n - mean) ** 2 / mean for n, mean in means)
            spread = math.sqrt(sum(2 + 1 / mean for _, mean in means))
            with self.subTest(seed=seed):
                self.assertEqual(len(means), 480)
                self.assertLess(abs(statistic - 480), 4 * spread)

    def test_demand_visibly_varies_in_the_route_file_but_not_in_medium(self):
        def busiest_over_quietest(times):       # 10-minute blocks of a one-hour run
            blocks = [sum(1 for t in times if 600 * k <= t < 600 * (k + 1)) for k in range(6)]
            return max(blocks) / min(blocks)
        for seed in seeds("train"):
            config = load_scenario("varied", seed=seed)
            times, peak = [t for t, _ in departures(config)], drawn_demand(config).peak
            near = [t for t in times if abs(t - peak.centre_s) < peak.width_s / 4]
            far = [t for t in times if abs(t - peak.centre_s) >= peak.width_s / 2]
            per_hour = (len(near) / (peak.width_s / 2), len(far) / (3600 - peak.width_s))
            with self.subTest(seed=seed):
                self.assertGreater(per_hour[0] / per_hour[1], 1.2)
        constant = [t for t, _ in departures(load_scenario("medium", duration=3600))]
        self.assertLess(busiest_over_quietest(constant), 1.2)
        ratios = [busiest_over_quietest([t for t, _ in departures(load_scenario("varied", seed=s))])
                  for s in seeds("train")]
        self.assertGreater(sorted(ratios)[len(ratios) // 2], 1.4)

    def test_draws_stay_in_range_and_cover_it(self):
        incident_counts, surge_counts, roads = set(), set(), set()
        for seed in range(300):
            config = load_scenario("varied", seed=seed)
            d = drawn_demand(config)
            self.assertEqual(len(d.base_vph), 8)
            self.assertTrue(all(100 <= rate <= 300 for rate in d.base_vph.values()))
            self.assertTrue(1.5 <= d.peak.factor <= 2.5 and 600 <= d.peak.width_s <= 1500)
            self.assertTrue(0.3 * 3600 <= d.peak.centre_s <= 0.7 * 3600)
            for s in d.surges:
                self.assertTrue(1.5 <= s.factor <= 3 and 0 <= s.start_s <= 3240 and s.entry in d.base_vph)
                self.assertTrue(60 <= s.end_s - s.start_s <= 180)
            for i in d.incidents:
                self.assertTrue(360 <= i.start_s <= 2880 and 120 <= i.duration_s <= 300)
                length = 250 if i.road_id[0] in "NS" else 300
                self.assertTrue(0.3 * length <= i.position_m <= 0.7 * length)
                self.assertEqual(i.route[0], i.road_id)
                roads.add(i.road_id)
            incident_counts.add(len(d.incidents))
            surge_counts.add(len(d.surges))
        self.assertEqual((incident_counts, surge_counts), ({0, 1}, {0, 1, 2, 3}))
        # Only roads into a signal, and all 12 of them.
        self.assertEqual(len(roads), 12)
        self.assertTrue(all(road.split("_")[1].startswith("J") for road in roads))

    def test_parts_draw_independently(self):
        config = load_scenario("varied", seed=1001)
        busier = replace(config.demand_profile, incidents=replace(config.demand_profile.incidents, count=(3, 3)))
        a, b = drawn_demand(config), drawn_demand(replace(config, demand_profile=busier))
        self.assertEqual((a.base_vph, a.peak, a.surges), (b.base_vph, b.peak, b.surges))
        self.assertEqual(len(b.incidents), 3)
        self.assertEqual(departures(config), departures(replace(config, demand_profile=busier)))

    def test_larger_grid_and_short_run(self):
        config = replace(load_scenario("varied", duration=90), network=NetworkSpec(id="g", rows=3, columns=4))
        document = demand_document(config)
        self.assertEqual(len(document["base_vph"]), 14)
        self.assertEqual(document["expected_rate"]["bin_start_s"], [0, 60])
        self.assertTrue(all(t < 90 for t, _ in departures(config)))

    def test_demand_document(self):
        document = demand_document(load_scenario("varied", seed=9001))
        self.assertEqual((document["split"], document["seed"], document["scenario_id"]), ("test", 9001, "varied"))
        json.dumps(document, allow_nan=False)
        constant = demand_document(load_scenario("medium"))
        self.assertEqual((constant["split"], constant["peak"], constant["surges"], constant["incidents"]),
                         ("unassigned", None, [], []))
        self.assertEqual({rate for rates in constant["expected_rate"]["entries_vph"].values() for rate in rates}, {600})


class ProfileParsing(unittest.TestCase):
    def test_varied_scenario(self):
        config = load_scenario("varied")
        self.assertEqual((config.demand_vph, config.duration, split_of(config.seed)), (200, 3600, "train"))
        self.assertEqual(config.demand_profile, parse_profile(PROFILE))

    def test_invalid_profiles_are_rejected(self):
        def change(*path, value=None, delete=False):
            def apply(profile):
                for key in path[:-1]:
                    profile = profile[key]
                if delete:
                    del profile[path[-1]]
                else:
                    profile[path[-1]] = value
            return apply
        cases = {
            "missing section": change("peak", delete=True),
            "missing key": change("surges", "factor", delete=True),
            "unknown key": change("peak", "shape", value="square"),
            "section is not a mapping": change("peak", value=[1, 2]),
            "single number": change("base_vph_per_entry", value=200),
            "reversed": change("base_vph_per_entry", value=[300, 100]),
            "zero demand": change("base_vph_per_entry", value=[0, 100]),
            "three values": change("base_vph_per_entry", value=[1, 2, 3]),
            "text": change("base_vph_per_entry", value=["100", "300"]),
            "boolean": change("surges", "count", value=[False, True]),
            "not a number": change("peak", "width_s", value=[600, float("nan")]),
            "infinite": change("peak", "width_s", value=[600, float("inf")]),
            "factor below 1": change("peak", "factor", value=[0.5, 2]),
            "fraction above 1": change("peak", "centre_fraction", value=[0.3, 1.2]),
            "fractional count": change("surges", "count", value=[0, 1.5]),
            "incident in the junction": change("incidents", "position_fraction", value=[0.3, 1.0]),
        }
        for label, apply in cases.items():
            profile = copy.deepcopy(PROFILE)
            apply(profile)
            with self.subTest(label), self.assertRaises(ValueError):
                parse_profile(profile)

    def test_formats(self):
        def parse(**changes):
            return parse_scenario(yaml.safe_dump(copy.deepcopy(VARIED) | changes))
        constant = {"vehicles_per_hour_per_entry": 300}
        shares = VARIED["demand"]["vehicle_shares"]
        self.assertEqual(parse(demand=constant).demand_vph, 300)                    # @3 allows a constant rate
        self.assertIsNone(parse(demand={"profile": PROFILE}).vehicle_shares)        # the mix is optional
        self.assertIsNone(parse(format="traffic-ai/scenario@2", demand={"profile": PROFILE}).vehicle_shares)
        for label, changes in {
            "profile in @1": {"format": "traffic-ai/scenario@1", "demand": {"profile": PROFILE}},
            "shares in @2": {"format": "traffic-ai/scenario@2"},
            "shares without a profile": {"demand": constant | {"vehicle_shares": shares}},
            "only shares": {"demand": {"vehicle_shares": shares}},
            "bad shares": {"demand": {"profile": PROFILE, "vehicle_shares": {"tram": [0.1, 0.2]}}},
            "both kinds": {"demand": constant | {"profile": PROFILE}},
            "neither kind": {"demand": {}},
            "turn lanes in @3": {"network": VARIED["network"] | {"turn_lanes": True}},
            "turn share in @3": {"network": VARIED["network"] | {"turn_share": 0.3}},
            "unknown format": {"format": "traffic-ai/scenario@5"},
        }.items():
            with self.subTest(label), self.assertRaises(ValueError):
                parse(**changes)


class SumoCheck(unittest.TestCase):
    def setUp(self):
        import importlib.util
        from traffic_simulation.backend import binary
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None or importlib.util.find_spec("jsonschema") is None:
            self.skipTest("Install simulation dependencies")

    def run_sumo(self, config, after_step=lambda *step: None):
        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.observations import validator
        from traffic_simulation.runner import Runner
        with tempfile.TemporaryDirectory() as directory:
            backend, rows = TraCIBackend(directory), []
            runner = Runner(config, backend, validator(), emit=rows.append,
                            run_id="00000000-0000-4000-8000-000000000001", after_step=after_step)
            try:
                runner.start()
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed", runner.error)
            return rows, json.loads((Path(directory) / "demand.json").read_text(encoding="utf-8"))

    def test_same_seed_gives_identical_results_and_demand_json(self):
        config = load_scenario("varied", seed=1002, duration=200)
        first, document = self.run_sumo(config)
        second, _ = self.run_sumo(config)
        other, _ = self.run_sumo(replace(config, seed=1003))
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(document, demand_document(config))

    def test_an_incident_blocks_its_road_for_the_drawn_duration(self):
        profile = load_scenario("varied").demand_profile
        profile = replace(profile, incidents=replace(profile.incidents, count=(1, 1), start_fraction=(0.2, 0.3),
                                                     duration_s=(120, 150)))
        config = replace(load_scenario("varied", seed=1001, duration=600), demand_profile=profile)
        [incident] = drawn_demand(config).incidents
        standing, passed, queued = [], set(), 0

        def watch(runner, data, *rest):
            nonlocal queued
            vehicle = runner.backend.connection.vehicle if runner.backend.connection else None
            ids = data["lanes"][incident.lane_id]["vehicle_ids"]
            if vehicle is None or "incident0" not in ids or "incident0" not in data["halted_vehicle_ids"]:
                return
            # At its stop: not yet driving on towards (and perhaps waiting at) the signal.
            if abs(vehicle.getLanePosition("incident0") - incident.position_m) > 1.5:
                return
            standing.append(data["time"])
            behind = {v for v in ids if v != "incident0"
                      and vehicle.getLanePosition(v) < vehicle.getLanePosition("incident0")}
            queued = max(queued, len(behind & set(data["halted_vehicle_ids"])))
            ahead = set(ids) - behind - {"incident0"}
            passed.update(ahead & watch.behind)
            watch.behind |= behind
        watch.behind = set()
        self.run_sumo(config, watch)
        self.assertLess(abs(standing[0] - incident.start_s), 10)
        self.assertAlmostEqual(standing[-1] - standing[0], incident.duration_s, delta=5)
        self.assertEqual(passed, set(), "nobody may get past the broken-down car")
        self.assertGreater(queued, 0, "traffic must queue behind it")


if __name__ == "__main__":
    unittest.main()
