"""Spillback detection against a hand-worked trace and against SUMO (decision 0013, plan step 17).

The trace: lane J1_J2_0 (a link from signal J1 to signal J2) and lane W_J1_0 (from the network
entry W), both 100 m long; jam spacing 7.5 m, so a lane is blocked when its free space
(100 m - queue extent) is below 7.5 m. Step 1 s; start at occupancy >= 0.90, end below 0.80,
minimum 5 s. Queue extents in metres:

    t       1  2  3   4   5  6  7  8  9  10 11 12 13 14 15 16
    J1_J2  50 90 95 100  80 92 93 79 91 95 50 90 95 96 97 98
    W_J1    0  0 95  95  95 95 95 95 95  0  0  0  0  0  0  0

Worked by hand:
  J1_J2: event 1 starts at t=2 (exactly 0.90) and survives t=5 (exactly 0.80, not below).
         It ends at t=8 (0.79): duration 6 s, peak 1.0 / 100 m. Blocked at t=3 (5 m free),
         t=4 (0 m) and t=7 (7 m), but not at t=6 (8 m): 3 s.
         Event 2 starts at t=9 and ends at t=11: 2 s, too short, not recorded.
         Event 3 starts at t=12 and is open at the end (t=16): 16 + 1 - 12 = 5 s, so it is
         recorded as ongoing. Peak 0.98 / 98 m, blocked t=13..16: 4 s.
         Lane totals: at or above 0.90 at t=2,3,4,6,7,9,10,12..16 = 12 s;
         blocked t=3,4,7,10,13..16 = 8 s.
  W_J1:  one entry event, t=3 to t=10, 7 s, blocked every one of those steps (5 m free): 7 s.
"""
import copy
import unittest

from traffic_simulation.spillback import SpillbackDetector, SpillbackParameters, check_document

LANES = {"J1_J2_0": "J2", "W_J1_0": "J1"}
UPSTREAM = {"J1_J2_0": "J1", "W_J1_0": "W"}
LENGTHS = {"J1_J2_0": 100.0, "W_J1_0": 100.0}
LINK = [50, 90, 95, 100, 80, 92, 93, 79, 91, 95, 50, 90, 95, 96, 97, 98]
ENTRY = [0, 0, 95, 95, 95, 95, 95, 95, 95, 0, 0, 0, 0, 0, 0, 0]


def detector():
    return SpillbackDetector(LANES, UPSTREAM, LENGTHS, jam_spacing_m=7.5, step_length_s=1)


def run_trace():
    spill = detector()
    for t, (link, entry) in enumerate(zip(LINK, ENTRY), start=1):
        spill.add_step(t, {"J1_J2_0": link, "W_J1_0": entry})
    return spill


class HandTrace(unittest.TestCase):
    def setUp(self):
        self.document = run_trace().document("00000000-0000-4000-8000-000000000001")
        self.events = self.document["events"]

    def test_events_with_road_and_timestamps(self):
        summary = [(e["lane_id"], e["road_id"], e["start_s"], e["end_s"], e["duration_s"], e["ongoing"])
                   for e in self.events]
        self.assertEqual(summary, [
            ("J1_J2_0", "J1_J2", 2, 8, 6, False),
            ("W_J1_0", "W_J1", 3, 10, 7, False),
            ("J1_J2_0", "J1_J2", 12, None, 5, True),
        ])

    def test_peaks_and_blocked_seconds(self):
        first, entry, ongoing = self.events
        self.assertEqual((first["peak_occupancy"], first["peak_queue_extent_m"], first["blocked_s"]), (1.0, 100, 3))
        self.assertEqual((entry["peak_occupancy"], entry["blocked_s"]), (0.95, 7))
        self.assertEqual((ongoing["peak_occupancy"], ongoing["peak_queue_extent_m"], ongoing["blocked_s"]), (0.98, 98, 4))

    def test_upstream_kind_separates_links_from_entries(self):
        self.assertEqual([(e["upstream_node"], e["upstream_kind"], e["intersection_id"]) for e in self.events],
                         [("J1", "signal", "J2"), ("W", "entry", "J1"), ("J1", "signal", "J2")])
        self.assertEqual(self.document["totals"], {"events": 3, "signal_events": 2, "entry_events": 1,
                                                   "roads_with_events": ["J1_J2", "W_J1"]})

    def test_lane_storage_and_totals(self):
        link = next(lane for lane in self.document["lanes"] if lane["lane_id"] == "J1_J2_0")
        self.assertAlmostEqual(link["storage_vehicles"], 100 / 7.5)
        self.assertEqual((link["time_at_or_above_start_s"], link["blocked_s"], link["events"]), (12, 8, 2))
        self.assertEqual((link["peak_occupancy"], link["peak_queue_extent_m"]), (1.0, 100))
        self.assertEqual(self.document["simulation_time_s"], 16)
        check_document(self.document)

    def test_reporting_does_not_end_an_open_event(self):
        spill = run_trace()
        spill.document("00000000-0000-4000-8000-000000000001")
        spill.add_step(17, {"J1_J2_0": 99, "W_J1_0": 0})
        spill.add_step(18, {"J1_J2_0": 10, "W_J1_0": 0})
        last = spill.events()[-1]
        self.assertEqual((last["start_s"], last["end_s"], last["duration_s"], last["ongoing"]), (12, 18, 6, False))
        self.assertEqual(last["peak_occupancy"], 0.99)

    def test_minimum_duration_and_thresholds_are_parameters(self):
        spill = SpillbackDetector(LANES, UPSTREAM, LENGTHS, 7.5, 1,
                                  SpillbackParameters(start_occupancy=0.9, end_occupancy=0.9, min_duration_s=0))
        for t, link in enumerate(LINK, start=1):
            spill.add_step(t, {"J1_J2_0": link, "W_J1_0": 0})
        # Without hysteresis every dip below 0.90 ends an event: t=5 and t=8 and t=11 split them.
        self.assertEqual([(e["start_s"], e["end_s"]) for e in spill.events()],
                         [(2, 5), (6, 8), (9, 11), (12, None)])

    def test_invalid_inputs_are_rejected(self):
        spill = detector()
        for extent in (-0.5, 100.5, float("nan")):
            with self.subTest(extent=extent), self.assertRaises(ValueError):
                spill.add_step(1, {"J1_J2_0": extent, "W_J1_0": 0})
        with self.assertRaises(ValueError):
            SpillbackParameters(start_occupancy=0.7, end_occupancy=0.8)
        with self.assertRaises(ValueError):
            SpillbackDetector(LANES, UPSTREAM, {**LENGTHS, "W_J1_0": 0}, 7.5, 1)
        with self.assertRaises(ValueError):
            SpillbackDetector(LANES, UPSTREAM, LENGTHS, 0, 1)

    def test_domain_checks(self):
        breakages = {
            "road differs from lane": lambda d: d["events"][0].update(road_id="J2_J3"),
            "too short": lambda d: d["events"][0].update(duration_s=4, end_s=6),
            "ongoing with an end": lambda d: d["events"][2].update(end_s=17),
            "duration mismatch": lambda d: d["events"][0].update(duration_s=7),
            "peak below start": lambda d: d["events"][0].update(peak_occupancy=0.85),
            "blocked longer than event": lambda d: d["events"][0].update(blocked_s=7),
            "overlapping events": lambda d: d["events"][2].update(start_s=7),
        }
        for name, breakage in breakages.items():
            broken = copy.deepcopy(self.document)
            breakage(broken)
            with self.subTest(name), self.assertRaises(ValueError):
                check_document(broken)


def require_sumo(test):
    import importlib.util
    from traffic_simulation.backend import binary
    try:
        binary("sumo")
        binary("netconvert")
    except FileNotFoundError as exc:
        test.skipTest(str(exc))
    if importlib.util.find_spec("traci") is None or importlib.util.find_spec("jsonschema") is None:
        test.skipTest("Install simulation dependencies")


class SumoCheck(unittest.TestCase):
    """Real SUMO: the queue extent equals one recomputed from SUMO's own FCD output."""

    def test_queue_extent_matches_sumo_fcd_and_events_are_recorded(self):
        from traffic_simulation.scenario import load_scenario
        self.check_against_fcd(load_scenario("high", duration=600))          # oversaturated: queues fill the links

    def test_the_same_holds_with_trucks_and_buses(self):
        from dataclasses import replace
        from traffic_simulation.scenario import load_scenario
        config = load_scenario("varied", duration=600)
        config = replace(config, demand_profile=replace(config.demand_profile, base_vph_per_entry=(1000, 1200)),
                         vehicle_shares={"truck": (0.3, 0.3), "bus": (0.1, 0.1)})
        self.check_against_fcd(config)

    def check_against_fcd(self, config):
        import tempfile
        import xml.etree.ElementTree as ET
        from pathlib import Path

        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.observations import validator
        from traffic_simulation.runner import Runner

        require_sumo(self)
        measured = {}
        with tempfile.TemporaryDirectory() as directory:
            backend = TraCIBackend(directory, fcd_output=True)
            runner = Runner(config, backend, validator())
            try:
                runner.start()
                spill = SpillbackDetector.from_backend(backend, config.step_length)

                def record(runner, data, *rest):
                    spill.after_step(runner, data, *rest)
                    measured[round(data["time"], 6)] = {lane: v["queue_extent_m"] for lane, v in data["lanes"].items()}
                runner.after_step = record
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed", runner.error)
            lengths = dict(backend.lane_lengths)
            self.assertEqual(backend.jam_spacing_m, 7.5)       # always a car: 5 m + 2.5 m minGap
            vehicle_length = {t.get("id"): float(t.get("length"))
                              for t in ET.parse(Path(directory) / "demand.rou.xml").getroot().iter("vType")}
            vehicle_type = {v.get("id"): v.get("type")
                            for v in ET.parse(Path(directory) / "demand.rou.xml").getroot().iter("vehicle")}
            # Recompute every lane's extent at every step from SUMO's FCD file (written by SUMO,
            # not over TraCI): stop line to the back of the farthest-upstream halted vehicle.
            expected = {}
            for _, element in ET.iterparse(Path(directory) / "fcd.xml"):
                if element.tag != "timestep":
                    continue
                extents = dict.fromkeys(lengths, 0.0)
                for vehicle in element.iter("vehicle"):
                    lane = vehicle.get("lane")
                    if lane in lengths and float(vehicle.get("speed")) < 0.1:
                        back = float(vehicle.get("pos")) - vehicle_length[vehicle_type[vehicle.get("id")]]
                        extents[lane] = min(lengths[lane], max(extents[lane], lengths[lane] - back))
                # FCD stamps a step with its start time; TraCI reports its end time (one step later).
                expected[round(float(element.get("time")) + config.step_length, 6)] = extents
                element.clear()

        compared = 0
        for time_s, extents in measured.items():
            for lane, extent in extents.items():
                self.assertAlmostEqual(extent, expected[time_s][lane], places=5, msg=f"{lane} @ {time_s} s")
                compared += 1
        self.assertEqual(compared, 600 * 12)
        self.assertGreater(max(max(e.values()) for e in measured.values()), 200, "the check must cover long queues")

        document = spill.document(runner.run_id)
        check_document(document)
        signal_events = [e for e in document["events"] if e["upstream_kind"] == "signal"]
        self.assertTrue(signal_events, "high demand must spill back between junctions")
        for event in signal_events:
            # A road between two signals, with its timestamps inside the run.
            self.assertRegex(event["road_id"], r"^J\d+_J\d+$")
            self.assertTrue(0 < event["start_s"] <= 600)
        # Occupancy recomputed from FCD reaches the start threshold at each event's start.
        for event in document["events"]:
            self.assertGreaterEqual(expected[event["start_s"]][event["lane_id"]] / lengths[event["lane_id"]], 0.9 - 1e-9)

    def test_cli_writes_spillback_json_and_low_demand_has_no_events(self):
        import json
        import tempfile
        from pathlib import Path

        from traffic_simulation.__main__ import main

        require_sumo(self)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            self.assertEqual(main(["--scenario", "low", "--duration", "300", "--output", str(output)]), 0)
            document = json.loads((output / "spillback.json").read_text(encoding="utf-8"))
        check_document(document)
        self.assertEqual(document["format"], "traffic-ai/spillback@1")
        self.assertEqual(len(document["lanes"]), 12)
        self.assertEqual(document["totals"]["events"], 0)
        self.assertLess(max(lane["peak_occupancy"] for lane in document["lanes"]), 0.5)
        kinds = {lane["road_id"]: lane["upstream_kind"] for lane in document["lanes"]}
        self.assertEqual(kinds["J1_J2"], "signal")
        self.assertEqual(kinds["W_J1"], "entry")


if __name__ == "__main__":
    unittest.main()
