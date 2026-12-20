"""Turn lanes, turning routes and the 12-signal grid scenario (decision 0024)."""
from collections import Counter
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation.backend import TraCIBackend
from traffic_simulation.controllers import is_green_state
from traffic_simulation.network import (NetworkSpec, lane_shares, onward_lanes, turn, turn_shares, weighted_routes,
                                        write_connections)
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import average_lane_vph, load_scenario, scheduled_vehicles

GRID = load_scenario("grid")
SPEC = GRID.network


class Options(unittest.TestCase):
    def test_invalid_options(self):
        for options in (dict(turn_lanes=True, lanes_per_direction=2), dict(turn_lanes=1), dict(turn_share=0),
                        dict(turn_share=1), dict(turn_share=True), dict(turn_share="0.3")):
            with self.subTest(options), self.assertRaises(ValueError):
                NetworkSpec(**options)

    def test_without_the_options_nothing_changes(self):
        corridor = load_scenario("varied").network
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(write_connections(corridor, Path(directory)))
        self.assertEqual({share for lanes in onward_lanes(corridor).values() for share in lanes.values()}, {1.0})
        self.assertEqual(set(lane_shares(corridor).values()), {1.0})
        self.assertEqual(corridor.lanes_per_road, 1)

    def test_the_grid_scenario(self):
        varied = load_scenario("varied")
        self.assertEqual((SPEC.id, SPEC.junction_count, SPEC.lanes_per_road, SPEC.turn_lanes, SPEC.turn_share),
                         ("grid-3x4-turns", 12, 2, True, 0.3))
        self.assertEqual((GRID.demand_profile, GRID.vehicle_shares, GRID.duration), (varied.demand_profile, varied.vehicle_shares, 3600))
        self.assertEqual(GRID.seed, 1001)

    def test_turns(self):
        self.assertEqual([turn(SPEC, "W2_J5", following) for following in ("J5_J6", "J5_J1", "J5_J9")], ["straight", "left", "right"])
        self.assertEqual([turn(SPEC, "N2_J2", following) for following in ("J2_J6", "J2_J3", "J2_J1")], ["straight", "left", "right"])


class Routes(unittest.TestCase):
    def test_every_car_turns_at_most_once_and_every_entry_shares_out_all_its_cars(self):
        totals = Counter()
        for route, weight in weighted_routes(SPEC):
            totals[route[0]] += weight
            self.assertTrue(all(a.split("_")[1] == b.split("_")[0] for a, b in zip(route, route[1:])), route)
            self.assertLessEqual(sum(turn(SPEC, a, b) != "straight" for a, b in zip(route, route[1:])), 1, route)
        self.assertEqual(len(totals), 14)
        for entry, total in totals.items():
            self.assertAlmostEqual(total, 1.0, places=12, msg=entry)

    def test_a_car_that_has_not_turned_yet_turns_with_the_share(self):
        shares = turn_shares(SPEC)
        for road, (straight, left, right) in {"W2_J5": ("J5_J6", "J5_J1", "J5_J9"), "N2_J2": ("J2_J6", "J2_J3", "J2_J1")}.items():
            self.assertEqual({k: round(v, 12) for k, v in shares[road].items()}, {straight: 0.7, left: 0.15, right: 0.15})
        # Cars that turned onto a row never turn again, so fewer turn at the next junctions.
        self.assertLess(shares["J5_J6"]["J6_J2"], 0.15)

    def test_drawn_routes_follow_the_shares(self):
        # At its first junction, a car from any entry drives straight on with 1 - 0.3.
        first = Counter(turn(SPEC, route[0], route[1]) for seed in (2001, 2002)
                        for _, route, _ in scheduled_vehicles(load_scenario("grid", seed=seed)))
        self.assertGreater(sum(first.values()), 4000)
        self.assertAlmostEqual(first["straight"] / sum(first.values()), 0.7, delta=0.02)
        self.assertAlmostEqual(first["left"] / (first["left"] + first["right"]), 0.5, delta=0.03)

    def test_lanes_carry_their_turns(self):
        shares = lane_shares(SPEC)
        roads = Counter()
        for lane, share in shares.items():
            roads[lane.rsplit("_", 1)[0]] += share
        self.assertTrue(all(abs(total - 1) < 1e-12 for total in roads.values()))
        self.assertAlmostEqual(shares["W2_J5_1"], 0.15)
        # Cars turning right into J6_J5 have turned already: they never take its left-turn lane.
        self.assertEqual(onward_lanes(SPEC)[("J2_J6", "J6_J5")], {"J6_J5_0": 1.0})
        self.assertEqual({k: round(v, 12) for k, v in onward_lanes(SPEC)[("W2_J5", "J5_J6")].items()}, {"J5_J6_0": 0.85, "J5_J6_1": 0.15})
        flows = average_lane_vph(GRID)
        self.assertAlmostEqual(flows["W2_J5_1"] / (flows["W2_J5_0"] + flows["W2_J5_1"]), 0.15)

    def test_connections_start_from_the_lane_of_their_turn_and_lead_into_every_lane(self):
        with tempfile.TemporaryDirectory() as directory:
            connections = ET.parse(write_connections(SPEC, Path(directory))).getroot()
        into = {}
        for c in connections:
            self.assertEqual(c.get("fromLane"), "1" if turn(SPEC, c.get("from"), c.get("to")) == "left" else "0", c.attrib)
            into.setdefault((c.get("from"), c.get("to")), set()).add(c.get("toLane"))
        self.assertEqual(set(map(frozenset, into.values())), {frozenset({"0", "1"})})
        self.assertEqual(len(into), 12 * 4 * 3)            # every junction, every road in, three ways out


class InSumo(unittest.TestCase):
    def test_signals_lanes_and_lane_changes(self):
        config = load_scenario("grid", seed=2001, duration=600)
        seen: dict[tuple[str, str], set[str]] = {}
        with tempfile.TemporaryDirectory() as directory:
            runner = Runner(config, TraCIBackend(directory), lambda row: None)

            def after_step(runner, data, signals, rows):
                for lane, values in data["lanes"].items():
                    for vehicle in values["vehicle_ids"]:
                        seen.setdefault((vehicle, lane.rsplit("_", 1)[0]), set()).add(lane)
            runner.after_step = after_step
            try:
                runner.start()
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            backend = runner.backend
            self.assertEqual((runner.state, runner.teleports, runner.collisions), ("completed", 0, 0))
            self.assertEqual(len(backend.lanes), 96)
            for junction, facts in backend.signal_facts.items():
                states = [phase["state"] for phase in facts["phases"]]
                greens = [i for i, state in enumerate(states) if is_green_state(state)]
                self.assertEqual(len(greens), 4, junction)
                for i in greens:                    # yellow, then all-red or another green with yellow
                    self.assertIn("y", states[i + 1], junction)
            for lane, facts in backend.lane_facts.items():
                self.assertEqual(facts["movements"], ["left"] if lane.endswith("_1") else ["right", "straight"], lane)
        changed = sum(len(lanes) > 1 for lanes in seen.values())
        self.assertGreater(len(seen), 2000)
        self.assertLess(changed / len(seen), 0.03, changed)


if __name__ == "__main__":
    unittest.main()
