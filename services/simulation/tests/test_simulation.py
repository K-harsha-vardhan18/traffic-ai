import importlib.util
import json
from pathlib import Path
import tempfile
import time
import subprocess
import unittest
from unittest.mock import Mock
from uuid import UUID
import xml.etree.ElementTree as ET

from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.observations import observation, validator
from traffic_simulation.runner import Runner
from traffic_simulation.controllers import (ControllerConfig, FixedTimeController, GreenDurationCommand,
    SignalState, Snapshot, Controller, is_green_state, validate_commands)
from traffic_simulation.network import NetworkSpec, route_choices, write_plain_xml
from traffic_simulation.sensors import Detector
from traffic_simulation.scenario import Config, available_scenarios, load_scenario, parse_scenario, write_routes

RUN = "00000000-0000-4000-8000-000000000001"
HAS_SCHEMA = importlib.util.find_spec("jsonschema") is not None


class FakeBackend:
    lanes = {"W_J1_0": "J1"}
    lane_lengths = {"W_J1_0": 100.0}
    detectors = [Detector("W_J1_0", "J1", "stop", 95.0), Detector("W_J1_0", "J1", "advance", 10.0)]
    signal_lanes = {}
    def __init__(self):
        self.time = 0
        self.closed = 0
    def start(self, config):
        self.config = config
    def close(self):
        self.closed += 1
    def step(self):
        self.time += self.config.step_length
        return {"time": self.time, "departed": ["v1"] if self.time == 1 else [],
                "arrived": ["v1"] if self.time == 2 else [], "signals": {},
                "teleport_started_ids": ["v2"] if self.time == 2 else [],
                "colliding_vehicle_ids": ["v3", "v4"] if self.time == 1 else [],
                "halted_vehicle_ids": ["v1"] if self.time == 1 else [],
                "detectors": {i: {"passed_speeds_mps": [], "occupancy_percent": 0.0} for i in ("W_J1_0:stop", "W_J1_0:advance")},
                "lanes": {"W_J1_0": {"vehicle_count": 2, "queue_length_vehicles": 1,
                                      "mean_speed_mps": 3, "waiting_time_s": 1, "occupancy_percent": 5}}}


class ScenarioTests(unittest.TestCase):
    def test_invalid_configuration(self):
        for kwargs in [{"network": "bad"}, {"demand_vph": 0}, {"duration": 0}, {"step_length": float("nan")},
                       {"duration": 1, "step_length": 2}, {"duration": 1, "step_length": .3}, {"seed": -1},
                       {"time_to_teleport": 0}, {"time_to_teleport": -2}, {"time_to_teleport": float("inf")},
                       {"controller": ControllerConfig(type="nope")}, {"controller": ControllerConfig(interval_s=0)},
                       {"controller": ControllerConfig(min_green_s=70)}, {"controller": ControllerConfig(interval_s=2.5)}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Config(**kwargs)

    def test_seed_and_demand(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "routes.xml"
            counts = []
            for scenario in ("low", "medium", "high"):
                counts.append(write_routes(load_scenario(scenario), p))
            write_routes(Config(), p)
            first = p.read_bytes()
            write_routes(Config(), p)
            self.assertEqual(first, p.read_bytes())
            write_routes(Config(seed=43), p)
            self.assertNotEqual(first, p.read_bytes())
            self.assertEqual(counts, sorted(set(counts)))

    def test_network_and_route_connectivity(self):
        with tempfile.TemporaryDirectory() as d:
            nod, edg = write_plain_xml(NetworkSpec(), Path(d))
            nodes = ET.parse(nod).getroot()
            edges = {e.get("id"): e.attrib for e in ET.parse(edg).getroot()}
        self.assertEqual({n.get("id") for n in nodes if n.get("type") == "traffic_light"}, {"J1", "J2", "J3"})
        for route in route_choices(NetworkSpec()):
            for a, b in zip(route, route[1:]):
                self.assertEqual(edges[a]["to"], edges[b]["from"])
                self.assertNotEqual(edges[a]["from"], edges[b]["to"])


class RunnerTests(unittest.TestCase):
    def make_runner(self, validate=lambda row: None):
        self.backend = FakeBackend()
        self.rows = []
        return Runner(Config(duration=2), self.backend, validate, self.rows.append, run_id=RUN)

    def test_pause_resume_completion(self):
        runner = self.make_runner()
        runner.start()
        runner.step()
        runner.pause()
        self.assertIsNone(runner.step())
        self.assertEqual(self.backend.time, 1)
        runner.resume()
        runner.step()
        self.assertEqual(runner.state, "completed")
        self.assertEqual(runner.summary()["average_completed_waiting_time_s"], 1)
        self.assertEqual(runner.arrived, 1)
        self.assertEqual(self.backend.closed, 1)
        runner.stop()
        self.assertEqual(self.backend.closed, 1)

    def test_teleports_and_collisions_are_counted(self):
        runner = self.make_runner()
        runner.start()
        runner.step()
        runner.step()
        summary = runner.summary()
        self.assertEqual(summary["teleports_started"], 1)
        self.assertEqual(summary["colliding_vehicles"], 2)
        self.assertEqual(summary["time_to_teleport_s"], -1)

    def test_stop_and_invalid_transitions(self):
        runner = self.make_runner()
        with self.assertRaises(RuntimeError): runner.resume()
        runner.start()
        with self.assertRaises(RuntimeError): runner.start()
        runner.pause()
        runner.stop()
        runner.stop()
        self.assertEqual(runner.state, "cancelled")
        self.assertEqual(self.backend.closed, 1)
        with self.assertRaises(RuntimeError): runner.step()

    def test_start_failure_closes(self):
        runner = self.make_runner()
        self.backend.start = Mock(side_effect=RuntimeError("startup"))
        with self.assertRaisesRegex(RuntimeError, "startup"): runner.start()
        self.assertEqual(runner.state, "failed")
        self.assertEqual(self.backend.closed, 1)

    def test_validation_failure_closes_without_emitting(self):
        runner = self.make_runner(Mock(side_effect=ValueError("invalid")))
        runner.start()
        with self.assertRaisesRegex(ValueError, "invalid"): runner.step()
        self.assertEqual(runner.state, "failed")
        self.assertEqual(self.rows, [])
        self.assertEqual(self.backend.closed, 1)

    def test_step_failure_closes(self):
        runner = self.make_runner()
        runner.start()
        self.backend.step = Mock(side_effect=RuntimeError("disconnected"))
        with self.assertRaisesRegex(RuntimeError, "disconnected"): runner.step()
        self.assertEqual(runner.state, "failed")
        self.assertEqual(self.backend.closed, 1)

    def test_deterministic_observations(self):
        results = []
        for _ in range(2):
            runner = self.make_runner()
            runner.start()
            while runner.state == "running": runner.step()
            results.append(self.rows)
        self.assertEqual(*results)


class MappingTests(unittest.TestCase):
    def test_empty_lane_and_stable_id(self):
        values = {"vehicle_count": 0, "queue_length_vehicles": 0, "mean_speed_mps": -1}
        row = observation(RUN, 1, 1, 1, "W_J1_0", "J1", values)
        self.assertEqual(row["mean_speed_mps"], 0)
        self.assertEqual(row["intersection_id"], "J1")
        self.assertEqual(UUID(row["observation_id"]).version, 5)
        self.assertEqual(row, observation(RUN, 1, 1, 1, "W_J1_0", "J1", values))

    def test_impossible_queue_rejected(self):
        with self.assertRaises(ValueError):
            observation(RUN, 1, 1, 1, "W_J1_0", "J1", {"vehicle_count": 0, "queue_length_vehicles": 1})

    @unittest.skipUnless(HAS_SCHEMA, "jsonschema not installed")
    def test_canonical_schema(self):
        validate = validator()
        row = observation(RUN, 1, 1, 1, "W_J1_0", "J1", {"vehicle_count": 2, "queue_length_vehicles": 1, "mean_speed_mps": 3})
        validate(row)
        from jsonschema import ValidationError
        for invalid in [row | {"occupancy": 5}, row | {"vehicle_count": -1}, row | {"run_id": "bad"}]:
            with self.assertRaises(ValidationError): validate(invalid)


class BackendCleanupTests(unittest.TestCase):
    def test_escalates_only_owned_process_and_closes_log(self):
        backend = TraCIBackend("unused")
        connection, process, log = Mock(), Mock(), Mock()
        backend.connection, backend.process, backend.log = connection, process, log
        process.wait.side_effect = [subprocess.TimeoutExpired("sumo", 5), subprocess.TimeoutExpired("sumo", 5), 0]
        backend.close()
        connection.close.assert_called_once_with(False)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        log.close.assert_called_once()
        backend.close()
        log.close.assert_called_once()

    def test_connection_close_error_still_reaps_process(self):
        backend = TraCIBackend("unused")
        connection, process = Mock(), Mock()
        backend.connection, backend.process = connection, process
        connection.close.side_effect = OSError("lost socket")
        with self.assertRaises(OSError): backend.close()
        process.wait.assert_called_once_with(timeout=5)


class IntegrationTests(unittest.TestCase):
    def test_sumo_reproducibility_smoke(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        runs = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as directory:
                rows = []
                runner = Runner(Config(duration=120), TraCIBackend(directory), validator(), rows.append, run_id=RUN)
                try:
                    runner.start()
                    while runner.state == "running": runner.step()
                finally:
                    runner.stop()
                self.assertEqual(runner.state, "completed")
                self.assertEqual(len(rows), 12 * 120)
                self.assertGreater(runner.departed, 0)
                self.assertGreater(runner.arrived, 0)
                self.assertEqual({r["intersection_id"] for r in rows}, {"J1", "J2", "J3"})
                # Teleports are disabled by default, so none may occur.
                self.assertEqual(runner.summary()["teleports_started"], 0)
                self.assertIsInstance(runner.summary()["colliding_vehicles"], int)
                runs.append(rows)
        self.assertEqual(*runs)

    def test_pause_resume_does_not_change_results(self):
        """Decision 0005: pausing freezes simulation time, so results are identical."""
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        config = load_scenario("medium", seed=42)

        def run(pause_at=()):
            with tempfile.TemporaryDirectory() as directory:
                rows, pauses = [], []
                runner = Runner(config, TraCIBackend(directory), validator(), rows.append, run_id=RUN)
                try:
                    runner.start()
                    while runner.state in {"running", "paused"}:
                        if runner.state == "running" and runner.steps in pause_at:
                            runner.pause()
                            pauses.append(runner.steps)
                            for _ in range(3):      # steps requested while paused do nothing
                                self.assertIsNone(runner.step())
                            time.sleep(0.2)         # wall-clock time passes; SUMO time does not
                            runner.resume()
                        runner.step()
                finally:
                    runner.stop()
                self.assertEqual(runner.state, "completed")
                self.assertEqual(sorted(pauses), sorted(pause_at))
                return rows, runner.summary()

        straight_rows, straight = run()
        steps = round(config.duration / config.step_length)
        # Early, mid-run, and just before the final step.
        paused_rows, paused = run(pause_at={1, steps // 2, steps - 1})
        self.assertEqual(len(straight_rows), 7200)
        self.assertEqual(straight["departed_vehicles"], 647)
        self.assertEqual(paused_rows, straight_rows)
        self.assertEqual(paused, straight)

    def test_sumo_teleports_are_counted_when_enabled(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        with tempfile.TemporaryDirectory() as directory:
            # High demand with a short threshold forces SUMO to teleport jammed vehicles.
            config = load_scenario("high", duration=300, time_to_teleport=10)
            runner = Runner(config, TraCIBackend(directory), validator(), run_id=RUN)
            try:
                runner.start()
                while runner.state == "running": runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed")
            self.assertGreater(runner.summary()["teleports_started"], 0)


if __name__ == "__main__":
    unittest.main()
