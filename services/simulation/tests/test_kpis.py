"""KPI calculator against a hand-calculated trace (decision 0009, plan step 14).

The trace: one intersection J1 with two single-lane approaches, W_J1 and N1_J1.
Step length 1 s, window 4 s, eight steps (t = 1..8); steps t=1..4 form window 0 and
t=5..8 window 1. Vehicles on each lane after each step, halted ones in [brackets]:

    t   W_J1_0        N1_J1_0   queue W  queue N
    1   a             -         0        0
    2   [a] b         d         1        0
    3   [a] [b]       [d]       2        1
    4   [b] c         -         1        0        a leaves W, d leaves N
    5   [b] [c]       -         2        0
    6   [c]           -         1        0        b leaves W
    7   c             -         0        0
    8   -             -         0        0        c leaves W

Worked by hand (rates = count / 4 s * 3600):
window 0
  W lane: arrivals a,b,c = 3 (2700 veh/h); departures a = 1 (900 veh/h);
          halted vehicle-seconds 1+2+1 = 4; queue mean (0+1+2+1)/4 = 1.0, max 2
  N lane: arrivals d = 1, departures d = 1, halted 1 s, queue mean 1/4 = 0.25, max 1
  delays: a halted at t=2,3 -> 2 s (leaves in window 0); d halted at t=3 -> 1 s
  J1: arrivals 4, departures 2 -> throughput 1800 veh/h, mean delay (2+1)/2 = 1.5 s,
      per-step queue 0,1,3,1 -> mean 1.25, max 3
window 1
  W lane: arrivals 0; departures b,c = 2 (1800 veh/h); halted 2+1 = 3 s;
          queue mean (2+1+0+0)/4 = 0.75, max 2
  delays: b halted t=3,4,5 -> 3 s; c halted t=5,6 -> 2 s; mean 2.5 s
  N lane: nothing; its mean delay is undefined (None)
  J1: departures 2 -> 1800 veh/h, mean delay 2.5 s, queue mean 0.75, max 2
"""
import unittest

from traffic_simulation.kpis import KpiCollector, approach_of

LANES = {"W_J1_0": "J1", "N1_J1_0": "J1"}
TRACE = [  # (t, W ids, N ids, halted ids)
    (1, ["a"], [], []),
    (2, ["a", "b"], ["d"], ["a"]),
    (3, ["a", "b"], ["d"], ["a", "b", "d"]),
    (4, ["b", "c"], [], ["b"]),
    (5, ["b", "c"], [], ["b", "c"]),
    (6, ["c"], [], ["c"]),
    (7, ["c"], [], []),
    (8, [], [], []),
]


def lanes_at(w_ids, n_ids, halted):
    return {"W_J1_0": {"vehicle_ids": w_ids, "queue_length_vehicles": len(set(w_ids) & set(halted))},
            "N1_J1_0": {"vehicle_ids": n_ids, "queue_length_vehicles": len(set(n_ids) & set(halted))}}


def run(trace=TRACE, window_s=4, teleported=None):
    collector = KpiCollector(LANES, step_length_s=1, window_s=window_s)
    for t, w_ids, n_ids, halted in trace:
        collector.add_step(t, lanes_at(w_ids, n_ids, halted), halted, (teleported or {}).get(t, ()))
    return collector.report()


def by(items, key, value):
    return next(item for item in items if item[key] == value)


class HandCalculatedTraceTests(unittest.TestCase):
    def setUp(self):
        self.report = run()
        self.w0, self.w1 = self.report["windows"]

    def test_windows(self):
        self.assertEqual([(w["start_s"], w["end_s"], w["duration_s"], w["partial"]) for w in self.report["windows"]],
                         [(0, 4, 4, False), (4, 8, 4, False)])
        self.assertEqual(self.report["still_on_approach"], 0)

    def test_window_0_lanes(self):
        w = by(self.w0["lanes"], "lane_id", "W_J1_0")
        self.assertEqual((w["arrivals"], w["departures"], w["halted_vehicle_s"], w["max_queue_vehicles"]), (3, 1, 4, 2))
        self.assertAlmostEqual(w["arrival_rate_vph"], 2700)
        self.assertAlmostEqual(w["departure_rate_vph"], 900)
        self.assertAlmostEqual(w["mean_queue_vehicles"], 1.0)
        n = by(self.w0["lanes"], "lane_id", "N1_J1_0")
        self.assertEqual((n["arrivals"], n["departures"], n["halted_vehicle_s"], n["max_queue_vehicles"]), (1, 1, 1, 1))
        self.assertAlmostEqual(n["mean_queue_vehicles"], 0.25)

    def test_window_0_delay_and_intersection(self):
        self.assertAlmostEqual(by(self.w0["approaches"], "approach_id", "W_J1")["mean_delay_s"], 2.0)
        self.assertAlmostEqual(by(self.w0["approaches"], "approach_id", "N1_J1")["mean_delay_s"], 1.0)
        j1 = by(self.w0["intersections"], "intersection_id", "J1")
        self.assertEqual((j1["arrivals"], j1["departures"], j1["max_queue_vehicles"]), (4, 2, 3))
        self.assertAlmostEqual(j1["throughput_vph"], 1800)
        self.assertAlmostEqual(j1["mean_delay_s"], 1.5)
        self.assertAlmostEqual(j1["mean_queue_vehicles"], 1.25)
        self.assertEqual((self.w0["network"]["approach_arrivals"], self.w0["network"]["approach_departures"]), (4, 2))
        self.assertAlmostEqual(self.w0["network"]["mean_queue_vehicles"], 1.25)

    def test_window_1(self):
        w = by(self.w1["lanes"], "lane_id", "W_J1_0")
        self.assertEqual((w["arrivals"], w["departures"], w["halted_vehicle_s"], w["max_queue_vehicles"]), (0, 2, 3, 2))
        self.assertAlmostEqual(w["mean_queue_vehicles"], 0.75)
        self.assertAlmostEqual(by(self.w1["approaches"], "approach_id", "W_J1")["mean_delay_s"], 2.5)
        self.assertIsNone(by(self.w1["approaches"], "approach_id", "N1_J1")["mean_delay_s"])
        j1 = by(self.w1["intersections"], "intersection_id", "J1")
        self.assertAlmostEqual(j1["throughput_vph"], 1800)
        self.assertAlmostEqual(j1["mean_delay_s"], 2.5)
        self.assertAlmostEqual(j1["mean_queue_vehicles"], 0.75)
        self.assertEqual(j1["max_queue_vehicles"], 2)


class EdgeCaseTests(unittest.TestCase):
    def test_partial_last_window_uses_its_covered_duration(self):
        report = run(TRACE[:6])                                     # t = 1..6: window 1 covers 2 s
        last = report["windows"][-1]
        self.assertEqual((last["duration_s"], last["partial"]), (2, True))
        w = by(last["lanes"], "lane_id", "W_J1_0")
        self.assertEqual(w["departures"], 1)                        # b leaves at t=6
        self.assertAlmostEqual(w["departure_rate_vph"], 1 / 2 * 3600)
        self.assertEqual(report["still_on_approach"], 1)            # c is still queued

    def test_teleported_vehicles_are_not_departures(self):
        report = run(teleported={4: ["a"]})                         # a vanishes at t=4 by teleport
        w0 = report["windows"][0]
        w = by(w0["lanes"], "lane_id", "W_J1_0")
        self.assertEqual((w["departures"], w["teleported"]), (0, 1))
        # a's 2 s are not averaged: W has no departures left, and J1's mean is d's 1 s alone.
        self.assertIsNone(by(w0["approaches"], "approach_id", "W_J1")["mean_delay_s"])
        self.assertAlmostEqual(by(w0["intersections"], "intersection_id", "J1")["mean_delay_s"], 1.0)

    def test_waiting_inside_the_junction_counts_as_delay(self):
        """Vehicle e crosses W's stop line at t=2, then waits in the junction box for t=2..3.

            t   on W_J1_0   in junction (from W_J1)       halted
            1   [e]         -                             e   1 s on the approach
            2   -           [e], back still on W_J1_0     e   departure at the stop line
            3   -           [e], back clear of W_J1_0     e
            4   -           -                             -   e has cleared J1: delay 3 s

        Approach halted time follows SUMO (any part on the lane): t=1 and t=2, so 2 s.
        Delay keeps counting until e is through: 3 s.
        """
        collector = KpiCollector(LANES, step_length_s=1, window_s=4)
        inside = lambda back: {"e": {"approach": "W_J1", "back_on_approach": back}}
        steps = [(1, ["e"], {}, ["e"]), (2, [], inside(True), ["e"]), (3, [], inside(False), ["e"]), (4, [], {}, [])]
        for t, w_ids, junction, halted in steps:
            collector.add_step(t, lanes_at(w_ids, [], halted), halted, (), junction)
        window = collector.report()["windows"][0]
        lane = by(window["lanes"], "lane_id", "W_J1_0")
        approach = by(window["approaches"], "approach_id", "W_J1")
        self.assertEqual((lane["departures"], lane["halted_vehicle_s"]), (1, 1))      # front on the lane only
        self.assertEqual((approach["departures"], approach["halted_vehicle_s"]), (1, 2))
        self.assertAlmostEqual(approach["mean_delay_s"], 3.0)
        self.assertEqual(approach["delayed_vehicles"], 1)

    def test_a_vehicle_inserted_standing_still_gains_no_time_in_its_first_step(self):
        """f is inserted halted at t=1 (queue spilled back to the entry), halts again at t=2,
        and leaves at t=3: 1 s halted, 1 s delay; it still counts as an arrival at t=1."""
        collector = KpiCollector(LANES, step_length_s=1, window_s=4)
        steps = [(1, ["f"], ["f"], ["f"]), (2, ["f"], ["f"], []), (3, [], [], []), (4, [], [], [])]
        for t, w_ids, halted, inserted in steps:
            collector.add_step(t, lanes_at(w_ids, [], halted), halted, (), {}, inserted)
        window = collector.report()["windows"][0]
        lane = by(window["lanes"], "lane_id", "W_J1_0")
        self.assertEqual((lane["arrivals"], lane["departures"], lane["halted_vehicle_s"]), (1, 1, 1))
        self.assertAlmostEqual(by(window["approaches"], "approach_id", "W_J1")["mean_delay_s"], 1.0)

    def test_window_must_be_whole_steps(self):
        with self.assertRaises(ValueError):
            KpiCollector(LANES, step_length_s=1, window_s=2.5)

    def test_approach_of(self):
        self.assertEqual(approach_of("J2_J1_0"), "J2_J1")
        self.assertEqual(approach_of("N10_J12_1"), "N10_J12")


RUN_ID = "00000000-0000-4000-8000-000000000001"


class TrafficKpisDocumentTest(unittest.TestCase):
    """The report as a TrafficKpis 1.0.0 document and its domain checks (decision 0010)."""

    def document(self, steps=6):
        collector = KpiCollector(LANES, step_length_s=1, window_s=4)
        for t, w_ids, n_ids, halted in TRACE[:steps]:
            collector.add_step(t, lanes_at(w_ids, n_ids, halted), halted)
        return collector.document(RUN_ID)

    def test_document_is_schema_valid(self):
        import importlib.util
        if importlib.util.find_spec("jsonschema") is None:
            self.skipTest("Install jsonschema")
        from traffic_simulation.kpis import kpi_validator
        document = self.document()
        kpi_validator()(document)
        self.assertEqual((document["schema_version"], document["run_id"], document["simulation_time_s"]),
                         ("1.0.0", RUN_ID, 6.0))
        self.assertEqual([(w["start_s"], w["end_s"], w["partial"]) for w in document["windows"]],
                         [(0, 4, False), (4, 6, True)])

    def test_domain_checks(self):
        import copy
        from traffic_simulation.kpis import check_kpis
        good = self.document()
        check_kpis(good)
        breakages = {
            "duration mismatch": lambda d: d["windows"][0].update(duration_s=3),
            "longer than the window": lambda d: d["windows"][0].update(end_s=5, duration_s=5),
            "gap between windows": lambda d: d["windows"][1].update(start_s=5, duration_s=1),
            "max below mean": lambda d: d["windows"][0]["lanes"][0].update(max_queue_vehicles=0),
            "unlisted intersection": lambda d: d["windows"][0]["approaches"][0].update(intersection_id="J9"),
            "duplicate lane": lambda d: d["windows"][0]["lanes"].append(d["windows"][0]["lanes"][0]),
            "ends after the report time": lambda d: d.update(simulation_time_s=5),
        }
        for name, breakage in breakages.items():
            broken = copy.deepcopy(good)
            breakage(broken)
            with self.subTest(name), self.assertRaises(ValueError):
                check_kpis(broken)


if __name__ == "__main__":
    unittest.main()


class SumoLaneDataCheck(unittest.TestCase):
    """Independent check with real SUMO: KPI counts equal SUMO's own laneData statistics."""

    def test_counts_match_sumo_lane_data(self):
        import importlib.util
        import tempfile
        import xml.etree.ElementTree as ET
        from pathlib import Path

        from traffic_simulation.backend import TraCIBackend, binary
        from traffic_simulation.observations import validator
        from traffic_simulation.runner import Runner
        from traffic_simulation.scenario import load_scenario

        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None or importlib.util.find_spec("jsonschema") is None:
            self.skipTest("Install simulation dependencies")

        config = load_scenario("medium", duration=600)        # above capacity: long queues and waits
        with tempfile.TemporaryDirectory() as directory:
            backend = TraCIBackend(directory, lane_data_period_s=60, tripinfo_output=True)
            runner = Runner(config, backend, validator())
            try:
                runner.start()
                kpis = KpiCollector(backend.lanes, config.step_length, window_s=60)
                runner.after_step = kpis.after_step
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed", runner.error)
            sumo = {}
            for interval in ET.parse(Path(directory) / "lanedata.xml").getroot().iter("interval"):
                for lane in interval.iter("lane"):
                    sumo[(round(float(interval.get("begin"))), lane.get("id"))] = lane.attrib
            trips = {t.get("id"): float(t.get("waitingTime"))
                     for t in ET.parse(Path(directory) / "tripinfo.xml").getroot().iter("tripinfo")}
        report = kpis.report()
        self.assertEqual(len(report["windows"]), 10)
        from traffic_simulation.kpis import kpi_validator
        kpi_validator()(kpis.document(runner.run_id))       # a real report is a valid TrafficKpis
        compared = halted_total = 0
        for window in report["windows"]:
            start = round(window["start_s"])
            for lane in window["lanes"]:
                theirs = sumo[(start, lane["lane_id"])]
                n = lambda key: float(theirs.get(key, 0))
                where = f"{lane['lane_id']} @ {start} s"
                # Stop-line counts: SUMO's entered (+ inserted) and left (+ trips ending there).
                self.assertEqual(lane["arrivals"], n("entered") + n("departed"), where)
                self.assertEqual(lane["departures"], n("left") + n("arrived"), where)
                compared += 1
            for approach in window["approaches"]:
                # SUMO counts a vehicle's waiting while any part of it is on the lane, which
                # includes vehicles halted inside the junction with their back still on it.
                waiting = sum(float(attrs.get("waitingTime", 0)) for (begin, lane_id), attrs in sumo.items()
                              if begin == start and approach_of(lane_id) == approach["approach_id"])
                self.assertAlmostEqual(approach["halted_vehicle_s"], waiting, places=6,
                                       msg=f"{approach['approach_id']} @ {start} s")
                halted_total += approach["halted_vehicle_s"]
        self.assertEqual(compared, 10 * 12)
        self.assertGreater(halted_total, 0, "the check must cover real queueing")
        self.assertGreater(sum(w["network"]["approach_departures"] for w in report["windows"]), 0)
        # Delay, independently: for every finished trip, the vehicle's delays summed over the
        # intersections it crossed equal SUMO's tripinfo waitingTime (in this corridor
        # vehicles only stop on approaches and inside junctions).
        self.assertGreater(len(trips), 100)
        self.assertGreater(sum(trips.values()), 0)
        for vehicle, waiting in trips.items():
            self.assertAlmostEqual(kpis.vehicle_delay_s.get(vehicle, 0.0), waiting, places=6, msg=vehicle)
