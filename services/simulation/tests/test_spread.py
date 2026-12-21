"""How a jam spreads (decision 0025): passed-on spillbacks and chains, by hand and in SUMO."""
import importlib.util
import unittest

from traffic_simulation.backend import binary
from traffic_simulation.compare import run_once
from traffic_simulation.scenario import load_scenario
from traffic_simulation.spread import feeds, spread


def event(lane, start, end):
    return {"lane_id": lane, "start_s": start, "end_s": end}


# A row of roads A -> J1 -> J2 -> J3 -> B; C_J2 turns into J2_J3, D_J2 only into J2_E.
FEEDS = {"J1_J2_0": frozenset({"J2_J3_0"}), "A_J1_0": frozenset({"J1_J2_0"}), "C_J2_0": frozenset({"J2_J3_0"}),
         "D_J2_0": frozenset({"J2_E_0"}), "J2_J3_0": frozenset({"J3_B_0"})}


class ByHand(unittest.TestCase):
    def test_a_jam_passed_along_three_roads(self):
        result = spread([event("A_J1_0", 30, 90), event("J2_J3_0", 10, 100), event("J1_J2_0", 20, 95)], FEEDS)
        self.assertEqual(result, {"passed_on_spillbacks": 2, "longest_chain_roads": 3})

    def test_a_full_road_the_lane_does_not_feed_passes_nothing_on(self):
        result = spread([event("J2_J3_0", 10, 100), event("D_J2_0", 20, 50), event("C_J2_0", 30, 60)], FEEDS)
        self.assertEqual(result, {"passed_on_spillbacks": 1, "longest_chain_roads": 2})          # only C_J2 feeds J2_J3

    def test_only_while_the_road_beyond_is_full(self):
        for later in (event("J1_J2_0", 100, 120),       # the road beyond cleared at 100
                      event("J1_J2_0", 10, 120)):       # same moment: nothing was passed on
            with self.subTest(later):
                self.assertEqual(spread([event("J2_J3_0", 10, 100), later], FEEDS), {"passed_on_spillbacks": 0, "longest_chain_roads": 1})

    def test_a_spillback_still_open_at_the_end_counts(self):
        result = spread([event("J2_J3_0", 10, None), event("J1_J2_0", 3000, None)], FEEDS)
        self.assertEqual(result, {"passed_on_spillbacks": 1, "longest_chain_roads": 2})

    def test_no_spillbacks(self):
        self.assertEqual(spread([], FEEDS), {"passed_on_spillbacks": 0, "longest_chain_roads": 0})

    def test_feeds_from_the_signal_facts(self):
        facts = {"J1": {"movements": [{"lane_id": "A_J1_0", "exit_lane_id": "J1_J2_0"}, {"lane_id": "A_J1_0", "exit_lane_id": "J1_J2_1"},
                                      {"lane_id": "A_J1_1", "exit_lane_id": "J1_N_0"}]}}
        self.assertEqual(feeds(facts), {"A_J1_0": frozenset({"J1_J2_0", "J1_J2_1"}), "A_J1_1": frozenset({"J1_N_0"})})


class InSumo(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def test_jams_spread_on_the_spillback_scenario(self):
        result = run_once(load_scenario("grid-jam", seed=2001, duration=900, controller_type="actuated"))
        self.assertGreater(result["spillbacks_between_junctions"], 5)
        self.assertGreaterEqual(result["passed_on_spillbacks"], 1)
        self.assertGreaterEqual(result["longest_chain_roads"], 2)
        self.assertGreater(result["blocked_between_junctions_s"], 0)
        self.assertGreater(result["blocked_entries_s"], result["blocked_between_junctions_s"])     # most cars wait outside
        self.assertEqual((result["teleports"], result["collisions"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
