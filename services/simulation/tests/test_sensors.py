"""Road sensors, queue estimates and what controllers may know (decision 0014, plan step 17a)."""
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.controllers import Controller, ControllerConfig
from traffic_simulation.network import NetworkSpec
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import Config, load_scenario
from traffic_simulation.sensors import (
    Detector, LaneSensors, QueueEstimator, SensorReport, SensorSystem, check_detector_observation,
    detector_validator, interval_for, place_detectors)

RUN = "00000000-0000-4000-8000-000000000001"


class Placement(unittest.TestCase):
    def test_both_sensors_on_every_lane(self):
        detectors = place_detectors({"W_J1_0": "J1", "J1_J2_0": "J2"}, {"W_J1_0": 292.8, "J1_J2_0": 30.0})
        self.assertEqual([(d.detector_id, d.intersection_id, d.position_m) for d in detectors], [
            ("J1_J2_0:stop", "J2", 25.0), ("J1_J2_0:advance", "J2", 15.0),
            ("W_J1_0:stop", "J1", 287.8), ("W_J1_0:advance", "J1", 15.0)])

    def test_short_lanes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "too short"):
            place_detectors({"W_J1_0": "J1"}, {"W_J1_0": 29.9})

    def test_interval_is_whole_steps(self):
        self.assertEqual([interval_for(step) for step in (1, 0.5, 2, 3, 5, 10)], [5, 5, 6, 6, 5, 10])


def sensors(arrived=0, left=0, occupancy=0.0):
    return LaneSensors(stop=SensorReport(left, occupancy, 5.0 if left else None),
                       advance=SensorReport(arrived, 0.0, 10.0 if arrived else None))


class EstimatorByHand(unittest.TestCase):
    """Sensors 75 m apart (room for 10 queued cars), 5 s intervals; approach 10 m/s, so an empty
    lane takes 7.5 s; 7.5 m per queued car; one queued car starts every 1.2 s of green."""

    def setUp(self):
        self.lane, self.time = QueueEstimator(75.0), 0

    def step(self, green=False, **reading):
        self.time += 5
        return self.lane.update(self.time, 5, sensors(**reading), green)

    def queue_up(self, cars):
        self.step(arrived=cars)
        for _ in range(3):
            estimate = self.step(occupancy=100.0)
        self.assertEqual((estimate.vehicles, estimate.queue), (cars, cars))

    def test_cars_join_after_driving_to_the_back_of_the_queue(self):
        # Two cars at t = 1.25 and 3.75 reach the stop line at 8.75 and 11.25.
        self.assertEqual((lambda e: (e.vehicles, e.queue))(self.step(arrived=2)), (2, 0))
        self.assertEqual((lambda e: (e.vehicles, e.queue))(self.step()), (2, 1))
        self.assertEqual((lambda e: (e.vehicles, e.queue))(self.step()), (2, 2))

    def test_green_discharges_the_queue(self):
        self.queue_up(6)
        first = self.step(green=True, left=1)
        self.assertEqual(first.vehicles, 5)
        self.assertAlmostEqual(first.queue, 6 - 5 / 1.2)            # 4.17 cars have started, 1 has left
        second = self.step(green=True, left=2)
        self.assertEqual((second.vehicles, second.queue), (3, 0))   # 8.3 > 6: all are moving

    def test_red_again_makes_the_remaining_cars_queue(self):
        self.queue_up(6)
        self.step(green=True, left=2)
        self.assertEqual(self.step(left=1).queue, 3)

    def test_blocked_exit_is_still_a_queue(self):
        self.queue_up(6)
        self.assertLess(self.step(green=True, occupancy=100.0).queue, 2)    # looks like a normal start
        for _ in range(3):                                                  # 10 s covered, nobody left
            self.assertEqual(self.step(green=True, occupancy=100.0).queue, 6)

    def test_a_clear_stop_line_on_green_removes_phantom_cars(self):
        self.queue_up(3)
        self.assertEqual(self.step(green=True).vehicles, 3)
        cleared = self.step(green=True)
        self.assertEqual((cleared.vehicles, cleared.queue), (0, 0))

    def test_a_clear_stop_line_on_red_removes_nothing(self):
        self.queue_up(3)
        for _ in range(4):
            self.assertEqual(self.step().queue, 3)

    def test_more_cars_out_than_in_does_not_go_negative(self):
        self.assertEqual(self.step(green=True, left=2).vehicles, 0)
        self.assertEqual(self.step(arrived=1).vehicles, 1)

    def test_the_queue_cannot_exceed_the_road(self):
        for _ in range(6):
            estimate = self.step(arrived=3, occupancy=100.0)
        self.assertEqual((estimate.vehicles, estimate.queue), (18, 10))


class Reports(unittest.TestCase):
    def system(self, rows, step=1):
        return SensorSystem(RUN, place_detectors({"W_J1_0": "J1"}, {"W_J1_0": 100.0}), {"J1": ["W_J1_0", "W_J1_0"]},
                            step, rows.append)

    @staticmethod
    def reading(speeds=(), occupancy=0.0):
        return {"passed_speeds_mps": list(speeds), "occupancy_percent": occupancy}

    def test_one_interval(self):
        rows = []
        system = self.system(rows)
        steps = [((), 0), ((10.0,), 60), ((), 0), ((12.0, 14.0), 40), ((), 0)]
        for t, (speeds, occupancy) in enumerate(steps, start=1):
            self.assertEqual((system.time_s, dict(system.reports), rows), (None, {}, []))   # nothing early
            system.add_step(t, {"W_J1_0:advance": self.reading(speeds, occupancy), "W_J1_0:stop": self.reading()}, {"J1": "rr"})
        self.assertEqual(system.time_s, 5)
        self.assertEqual(system.reports["W_J1_0"].advance, SensorReport(3, 20.0, 12.0))
        self.assertEqual(system.reports["W_J1_0"].stop, SensorReport(0, 0.0, None))
        self.assertEqual(system.queues["W_J1_0"].vehicles, 3)
        self.assertEqual([(r["detector_id"], r["simulation_time_s"], r["interval_s"], r["vehicle_count"]) for r in rows],
                         [("W_J1_0:stop", 5, 5, 0), ("W_J1_0:advance", 5, 5, 3)])
        # The next interval starts from zero.
        for t in range(6, 11):
            system.add_step(t, {"W_J1_0:advance": self.reading(), "W_J1_0:stop": self.reading()}, {"J1": "rr"})
        self.assertEqual(system.reports["W_J1_0"].advance.vehicle_count, 0)

    def test_published_data_is_read_only(self):
        system = self.system([], step=5)
        system.add_step(5, {"W_J1_0:advance": self.reading(), "W_J1_0:stop": self.reading()}, {"J1": "rr"})
        with self.assertRaises(TypeError):
            system.queues["W_J1_0"] = None
        with self.assertRaises(AttributeError):
            system.reports["W_J1_0"].stop.vehicle_count = 3

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Install simulation dependencies")
    def test_contract(self):
        rows = []
        self.system(rows, step=5).add_step(
            5, {"W_J1_0:advance": self.reading([9.0], 10), "W_J1_0:stop": self.reading((), 100)}, {"J1": "rr"})
        validate = detector_validator()
        for row in rows:
            validate(row)
        row = rows[1]
        for label, change in {"speed without cars": {"vehicle_count": 0}, "cars without speed": {"mean_speed_mps": None},
                              "id of another lane": {"detector_id": "X_J1_0:advance"}}.items():
            with self.subTest(label), self.assertRaises(ValueError):
                check_detector_observation(row | change)
        for change in ({"occupancy_percent": 101}, {"vehicle_ids": ["v1"]}, {"position": "middle"}):
            with self.subTest(change), self.assertRaises(Exception):
                validate(row | change)


class Recorder(Controller):
    """Keeps everything it is ever given."""
    name = "recorder"

    def __init__(self):
        super().__init__(ControllerConfig())
        self.snapshots = []

    def decide(self, snapshot):
        self.snapshots.append(snapshot)
        return []


def reachable(root):
    """Every object that can be reached from ``root`` through attributes, items and elements."""
    stack, seen = [root], {}
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen[id(item)] = item
        if isinstance(item, (str, bytes, int, float, type(None), type)):
            continue
        if isinstance(item, Mapping):
            stack += [*item.keys(), *item.values()]
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack += list(item)
        elif is_dataclass(item):
            stack += [getattr(item, f.name) for f in fields(item)]
        stack += list(getattr(item, "__dict__", {}).values())
        stack += [x for x in (getattr(item, "__self__", None), getattr(item, "__closure__", None)) if x is not None]
        if type(item).__name__ == "cell":
            stack.append(item.cell_contents)
    return list(seen.values())


class SecretBackend:
    """A fake whose exact lane values, vehicle ids and raw data are all recognizable."""
    lanes = {"W_J1_0": "J1"}
    lane_lengths = {"W_J1_0": 100.0}
    detectors = [Detector("W_J1_0", "J1", "stop", 95.0), Detector("W_J1_0", "J1", "advance", 10.0)]
    signal_lanes = {"J1": ["W_J1_0"]}
    phases = {"J1": [{"duration": "30", "state": "r"}]}
    SECRET = 987654

    def start(self, config):
        self.time = 0

    def close(self):
        pass

    def step(self):
        self.time += 1
        return {"time": self.time, "departed": ["SECRET"], "arrived": [], "teleport_started_ids": [],
                "colliding_vehicle_ids": [], "halted_vehicle_ids": ["SECRET"], "junction_vehicles": {"SECRET": {}},
                "signals": {"J1": {"phase": 0, "state": "r", "next_switch": 99, "spent": self.time}},
                "detectors": {"W_J1_0:stop": {"passed_speeds_mps": [], "occupancy_percent": 0.0},
                              "W_J1_0:advance": {"passed_speeds_mps": [7.0], "occupancy_percent": 50.0}},
                "lanes": {"W_J1_0": {"vehicle_count": self.SECRET, "queue_length_vehicles": self.SECRET,
                                      "mean_speed_mps": self.SECRET, "queue_extent_m": self.SECRET,
                                      "waiting_time_s": self.SECRET, "vehicle_ids": ["SECRET"]}}}


class InformationBarrier(unittest.TestCase):
    def test_no_exact_value_is_reachable_from_a_controller(self):
        controller, backend = Recorder(), SecretBackend()
        runner = Runner(Config(duration=30, seed=123456789), backend, lambda row: None, run_id=RUN, controller=controller)
        runner.start()
        while runner.state == "running":
            runner.step()
        self.assertEqual(len(controller.snapshots), 5)
        self.assertEqual(controller.snapshots[-1].queues["W_J1_0"].vehicles, 25)    # it does get the sensors
        found = reachable(controller)
        self.assertGreater(len(found), 50)
        for item in found:
            self.assertNotIsInstance(item, (SecretBackend, Runner, SensorSystem, QueueEstimator, Config))
            if isinstance(item, (str, int, float)):
                self.assertNotIn(item, ("SECRET", SecretBackend.SECRET, 123456789))
        # The search itself works: it finds the secrets when they are handed over.
        self.assertIn(SecretBackend.SECRET, [x for x in reachable({"a": [backend.step()]}) if isinstance(x, int)])

    def test_snapshot_fields(self):
        from traffic_simulation.controllers import NetworkInfo, Snapshot
        # Adding a field here is a decision about what controllers may know (decision 0014).
        self.assertEqual({f.name for f in fields(Snapshot)},
                         {"time_s", "signals", "lane_intersections", "sensor_time_s", "sensors", "queues",
                          "lane_signals"})                  # what signals.jsonl records, decision 0021
        self.assertEqual({f.name for f in fields(NetworkInfo)},
                         {"lane_intersections", "phases", "lane_lengths_m", "detectors",
                          "signals", "average_vph",         # fixed facts, decision 0020
                          "lanes", "spec"})                 # fixed facts, decision 0021


class ScrambledBackend(TraCIBackend):
    """Real SUMO, but every exact lane value is replaced by nonsense."""
    def step(self):
        data = super().step()
        for lane in data["lanes"].values():
            lane.update(vehicle_count=77, queue_length_vehicles=55, mean_speed_mps=1.0, waiting_time_s=9e9,
                        occupancy_percent=0, vehicle_ids=[], queue_extent_m=0.0)
        data["halted_vehicle_ids"], data["junction_vehicles"] = [], {}
        return data


class SumoCheck(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None or importlib.util.find_spec("jsonschema") is None:
            self.skipTest("Install simulation dependencies")

    def run_sumo(self, config, backend_type=TraCIBackend, after_step=lambda *step: None, **options):
        controller, rows = Recorder(), []
        with tempfile.TemporaryDirectory() as directory:
            backend = backend_type(directory, **options)
            runner = Runner(config, backend, lambda row: None, run_id=RUN, controller=controller,
                            after_step=after_step, emit_detector=rows.append)
            try:
                runner.start()
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed", runner.error)
            e1 = Path(directory) / "e1.xml"
            intervals = [i.attrib for i in ET.parse(e1).getroot().iter("interval")] if e1.exists() else []
        return controller, rows, intervals, backend

    def test_sensors_agree_with_sumos_own_detector_statistics(self):
        errors = []

        def compare(runner, data, signals, rows):
            if runner.steps % 5 == 0:
                errors.extend(runner.sensors.queues[lane].vehicles - values["vehicle_count"]
                              for lane, values in data["lanes"].items())
        _, rows, intervals, _ = self.run_sumo(load_scenario("varied", seed=1001, duration=600), after_step=compare,
                                              detector_output=True)
        self.assertEqual(len(rows), 24 * 120)
        self.assertEqual(len(intervals), 24 * 10)
        validate, passed = detector_validator(), 0
        for theirs in intervals:
            begin = float(theirs["begin"])
            ours = [r for r in rows if r["detector_id"] == theirs["id"] and begin < r["simulation_time_s"] <= begin + 60]
            count = sum(r["vehicle_count"] for r in ours)
            label = f"{theirs['id']} @ {begin}"
            self.assertEqual(len(ours), 12)
            self.assertEqual(count, int(theirs["nVehContrib"]), label)
            self.assertAlmostEqual(sum(r["occupancy_percent"] for r in ours) / 12, float(theirs["occupancy"]), delta=0.02, msg=label)
            if count:
                speed = sum(r["vehicle_count"] * r["mean_speed_mps"] for r in ours if r["vehicle_count"]) / count
                self.assertAlmostEqual(speed, float(theirs["speed"]), delta=0.02, msg=label)
            passed += count
        for row in rows:
            validate(row)
        self.assertGreater(passed, 500)
        # Vehicles on the lane, from sensor counts alone, against SUMO's exact number.
        self.assertLess(sum(map(abs, errors)) / len(errors), 0.5)

    def test_controller_inputs_do_not_depend_on_exact_lane_values(self):
        config = load_scenario("medium", duration=120)
        real, real_rows, _, _ = self.run_sumo(config)
        scrambled, scrambled_rows, _, _ = self.run_sumo(config, ScrambledBackend)
        self.assertEqual(len(real.snapshots), 23)
        self.assertEqual([repr(s) for s in real.snapshots], [repr(s) for s in scrambled.snapshots])
        self.assertEqual(real_rows, scrambled_rows)
        self.assertTrue(any(q.queue > 3 for q in real.snapshots[-1].queues.values()))

    def test_grid_has_both_sensors_on_every_incoming_lane(self):
        from dataclasses import replace
        config = replace(load_scenario("medium", duration=10), network=NetworkSpec(id="grid-3x4", rows=3, columns=4))
        controller, rows, _, backend = self.run_sumo(config)
        self.assertEqual(len(backend.detectors), 96)
        self.assertEqual({d.lane_id for d in controller.network.detectors}, set(backend.lanes))
        for d in backend.detectors:
            expected = 15.0 if d.position == "advance" else backend.lane_lengths[d.lane_id] - 5
            self.assertAlmostEqual(d.position_m, expected, places=6)
        self.assertEqual(len(rows), 96 * 2)

    def test_cli_writes_detectors_jsonl(self):
        from traffic_simulation.__main__ import main
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            # 63 s: the last, incomplete interval is not reported.
            self.assertEqual(main(["--scenario", "low", "--duration", "63", "--output", str(output)]), 0)
            rows = [json.loads(line) for line in (output / "detectors.jsonl").read_text(encoding="utf-8").splitlines()]
            first = json.loads((output / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()[0])
        validate = detector_validator()
        for row in rows:
            validate(row)
        self.assertEqual((len(rows), rows[-1]["simulation_time_s"]), (24 * 12, 60))
        self.assertNotIn("detectors", first)


if __name__ == "__main__":
    unittest.main()
