"""Scenario YAML configs and the Controller interface."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import yaml

from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.controllers import (
    Controller, ControllerConfig, FixedTimeController, GreenDurationCommand, SignalState, Snapshot,
    create_controller, is_green_state, validate_commands)
from traffic_simulation.network import NetworkSpec
from traffic_simulation.observations import validator
from traffic_simulation.runner import Runner
from traffic_simulation.sensors import Detector
from traffic_simulation.scenario import (
    SCENARIO_DIR, Config, available_scenarios, load_scenario, parse_scenario, write_routes)

RUN = "00000000-0000-4000-8000-000000000001"
HAS_SCHEMA = importlib.util.find_spec("jsonschema") is not None
MEDIUM = (SCENARIO_DIR / "medium.yaml").read_text(encoding="utf-8")


class ScenarioConfigTests(unittest.TestCase):
    def test_registry_scenarios_load(self):
        self.assertEqual(available_scenarios(), ["grid", "grid-jam", "high", "low", "medium", "varied"])
        demand = {name: load_scenario(name).demand_vph for name in ("low", "medium", "high")}
        self.assertEqual(demand, {"low": 180, "medium": 600, "high": 1200})
        config = load_scenario("medium")
        self.assertEqual((config.scenario_id, config.network, config.seed, config.duration, config.step_length,
                          config.time_to_teleport), ("medium", NetworkSpec(), 42, 600, 1, -1))
        self.assertEqual(config.controller, ControllerConfig("fixed_time", 5, 5, 60))
        self.assertEqual(len(config.source_sha256), 64)

    def test_registry_matches_previous_built_in_demand(self):
        # Routes must equal the pre-YAML defaults so recorded results stay reproducible.
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.xml", Path(d) / "b.xml"
            write_routes(load_scenario("medium"), a)
            write_routes(Config(), b)
            self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_overrides(self):
        config = load_scenario("low", seed=7, duration=120, time_to_teleport=30, controller_type="fixed_time",
                               step_length=None)
        self.assertEqual((config.seed, config.duration, config.time_to_teleport, config.step_length), (7, 120, 30, 1))
        with self.assertRaises(ValueError):
            load_scenario("low", controller_type="nope")
        with self.assertRaises(ValueError):
            load_scenario("low", duration=10.5)

    def test_unknown_name_and_source_rules(self):
        for kwargs in [{}, {"name": "medium", "path": SCENARIO_DIR / "medium.yaml"}, {"name": "../medium"},
                       {"name": "nope"}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                load_scenario(**kwargs)

    def test_file_path_loading(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "custom.yaml"
            path.write_text(MEDIUM.replace("id: medium", "id: custom").replace("seed: 42", "seed: 9"), encoding="utf-8")
            config = load_scenario(path=path)
            self.assertEqual((config.scenario_id, config.seed), ("custom", 9))

    def test_strict_parsing(self):
        cases = {
            "unknown top key": MEDIUM + "extra: 1\n",
            "unknown demand key": MEDIUM.replace("demand:\n", "demand:\n  surge: 2\n"),
            "unknown controller key": MEDIUM.replace("controller:\n", "controller:\n  gain: 2\n"),
            "missing seed": MEDIUM.replace("seed: 42\n", ""),
            "missing controller type": MEDIUM.replace("  type: fixed_time\n", ""),
            "wrong format": MEDIUM.replace("traffic-ai/scenario@1\nid", "traffic-ai/scenario@5\nid"),
            "network as a string": yaml.safe_dump(yaml.safe_load(MEDIUM) | {"network": "corridor-3"}),
            "unknown generator": MEDIUM.replace("generator: grid", "generator: osm"),
            "unknown network key": MEDIUM.replace("  rows: 1\n", "  rows: 1\n  diagonal: true\n"),
            "missing columns": MEDIUM.replace("  columns: 3", "  #columns: 3"),
            "zero rows": MEDIUM.replace("  rows: 1\n", "  rows: 0\n"),
            "fractional lanes": MEDIUM.replace("lanes_per_direction: 1", "lanes_per_direction: 1.5"),
            "not a mapping": "- 1\n- 2\n",
        }
        for label, text in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                parse_scenario(text)
        with self.assertRaises(ValueError):
            parse_scenario(MEDIUM, expected_id="low")


def signal(phase=0, state="GGgrrrGGgrrr", in_phase=10.0, remaining=20.0, junction="J1"):
    return SignalState(junction, phase, state, in_phase, remaining)


def snapshot(**signals):
    return Snapshot(10.0, signals or {"J1": signal()}, {"W_J1_0": "J1"})


class ControllerInterfaceTests(unittest.TestCase):
    config = ControllerConfig(min_green_s=5, max_green_s=60)

    def test_green_detection(self):
        self.assertTrue(is_green_state("GGgrrrGGgrrr"))
        self.assertFalse(is_green_state("yyyrrryyyrrr"))
        self.assertFalse(is_green_state("rrrrrrrrrrrr"))
        self.assertFalse(is_green_state("GGgyyyGGgrrr"))

    def test_fixed_time_issues_no_commands(self):
        controller = create_controller(ControllerConfig())
        self.assertIsInstance(controller, FixedTimeController)
        self.assertEqual(controller.decide(snapshot()), [])
        with self.assertRaises(ValueError):
            create_controller(ControllerConfig(type="nope"))

    def test_valid_command_passes(self):
        commands = [GreenDurationCommand("J1", 35.0)]       # 10 s elapsed + 35 = 45 s green
        self.assertEqual(validate_commands(commands, snapshot(), self.config), commands)
        self.assertEqual(validate_commands([GreenDurationCommand("J1", 0)], snapshot(), self.config)[0].remaining_s, 0)

    def test_unsafe_or_malformed_commands_rejected(self):
        yellow = snapshot(J1=signal(phase=1, state="yyyrrryyyrrr"))
        all_red = snapshot(J1=signal(phase=2, state="rrrrrrrrrrrr"))
        cases = [
            ("yellow", [GreenDurationCommand("J1", 10)], yellow),
            ("all red", [GreenDurationCommand("J1", 10)], all_red),
            ("unknown junction", [GreenDurationCommand("J9", 10)], snapshot()),
            ("duplicate", [GreenDurationCommand("J1", 10), GreenDurationCommand("J1", 11)], snapshot()),
            ("negative", [GreenDurationCommand("J1", -1)], snapshot()),
            ("nan", [GreenDurationCommand("J1", float("nan"))], snapshot()),
            ("above max green", [GreenDurationCommand("J1", 51)], snapshot()),
            ("below min green", [GreenDurationCommand("J1", 0)], snapshot(J1=signal(in_phase=2))),
            ("wrong type", [("J1", 10)], snapshot()),
        ]
        for label, commands, snap in cases:
            with self.subTest(label), self.assertRaises(ValueError):
                validate_commands(commands, snap, self.config)


class SignalFakeBackend:
    """Two-phase fake: green for 8 s then yellow for 5 s, repeating.

    Like SUMO, the phase reported at time t is the one that ran during (t-1, t],
    and ``spent`` counts seconds in that phase including the step ending at t.
    """
    lanes = {"W_J1_0": "J1"}
    lane_lengths = {"W_J1_0": 100.0}
    detectors = [Detector("W_J1_0", "J1", "stop", 95.0), Detector("W_J1_0", "J1", "advance", 10.0)]
    signal_lanes = {"J1": ["W_J1_0"] * 4}

    def __init__(self):
        self.time = 0
        self.closed = 0
        self.applied = []

    def start(self, config):
        self.config = config

    def close(self):
        self.closed += 1

    def apply(self, commands):
        self.applied.append((self.time, list(commands)))

    def step(self):
        self.time += 1
        position = (self.time - 1) % 13
        green = position < 8
        spent = position + 1 if green else position - 7
        return {"time": self.time, "departed": [], "arrived": [], "teleport_started_ids": [],
                "colliding_vehicle_ids": [], "halted_vehicle_ids": [],
                "signals": {"J1": {"phase": 0 if green else 1, "state": "GrGr" if green else "yryr",
                                   "next_switch": self.time + 1, "spent": spent}},
                "detectors": {i: {"passed_speeds_mps": [], "occupancy_percent": 0.0} for i in ("W_J1_0:stop", "W_J1_0:advance")},
                "lanes": {"W_J1_0": {"vehicle_count": 0, "queue_length_vehicles": 0, "mean_speed_mps": 0,
                                      "waiting_time_s": 0, "occupancy_percent": 0}}}


class RecordingController(Controller):
    name = "recording"

    def __init__(self, config, command_factory=None):
        super().__init__(config)
        self.snapshots = []
        self.command_factory = command_factory or (lambda snap: [])

    def reset(self, network):
        super().reset(network)
        self.reset_with = network

    def decide(self, snap):
        self.snapshots.append(snap)
        return self.command_factory(snap)


class RunnerControllerTests(unittest.TestCase):
    def run_fake(self, controller, duration=20):
        config = Config(duration=duration, controller=ControllerConfig(interval_s=5, min_green_s=1, max_green_s=60))
        backend = SignalFakeBackend()
        diagnostics = []
        runner = Runner(config, backend, lambda row: None, diagnostics=diagnostics.append, run_id=RUN,
                        controller=controller)
        runner.start()
        while runner.state == "running":
            runner.step()
        return runner, backend, diagnostics

    def test_controller_called_every_interval_except_final_step(self):
        controller = RecordingController(ControllerConfig())
        runner, backend, _ = self.run_fake(controller)
        self.assertEqual([s.time_s for s in controller.snapshots], [5, 10, 15])
        self.assertEqual(controller.reset_with.intersections, ["J1"])
        self.assertEqual(backend.applied, [])
        self.assertEqual(runner.state, "completed")

    def test_snapshot_reports_time_in_phase(self):
        controller = RecordingController(ControllerConfig())
        self.run_fake(controller, duration=20)
        j1 = [s.signals["J1"] for s in controller.snapshots]
        # Green for t=1..8, yellow for t=9..13, green again from t=14.
        self.assertEqual([(s.phase_index, s.time_in_phase_s) for s in j1], [(0, 5), (1, 2), (0, 2)])

    def test_valid_commands_are_applied_and_recorded(self):
        def extend(snap):
            s = snap.signals["J1"]
            return [GreenDurationCommand("J1", 20 - s.time_in_phase_s)] if s.is_green else []
        runner, backend, diagnostics = self.run_fake(RecordingController(ControllerConfig(), extend))
        self.assertEqual([t for t, _ in backend.applied], [5, 15])
        self.assertEqual(runner.summary()["controller_commands_applied"], 2)
        recorded = [d["controller_commands"] for d in diagnostics if d["controller_commands"]]
        self.assertEqual(recorded[0], [{"intersection_id": "J1", "remaining_s": 15}])

    def test_unsafe_command_fails_run_and_closes(self):
        always = RecordingController(ControllerConfig(), lambda snap: [GreenDurationCommand("J1", 1)])
        config = Config(duration=20, controller=ControllerConfig(interval_s=5, min_green_s=1, max_green_s=60))
        backend = SignalFakeBackend()
        runner = Runner(config, backend, lambda row: None, run_id=RUN, controller=always)
        runner.start()
        with self.assertRaisesRegex(ValueError, "not green"):
            while runner.state == "running":
                runner.step()
        self.assertEqual(runner.state, "failed")
        self.assertEqual(backend.closed, 1)
        self.assertEqual([t for t, _ in backend.applied], [5])   # t=10 is yellow: rejected, never applied


class ExtendGreenTo45(Controller):
    """Test-only controller: every green phase lasts 45 s instead of 30 s."""
    name = "extend_green_45"

    def decide(self, snap):
        return [GreenDurationCommand(j, 45 - s.time_in_phase_s)
                for j, s in sorted(snap.signals.items()) if s.is_green and s.time_in_phase_s < 45]


class SumoControllerTests(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def first_green_length(self, controller):
        config = load_scenario("medium", duration=120)
        with tempfile.TemporaryDirectory() as directory:
            diagnostics = []
            runner = Runner(config, TraCIBackend(directory), validator(), diagnostics=diagnostics.append,
                            run_id=RUN, controller=controller)
            try:
                runner.start()
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(runner.state, "completed")
            # The phase reported at time t ran during (t-1, t], so the first
            # non-green report at time T means the green lasted T - 1 seconds.
            switches = [d["time"] for d in diagnostics if d["signals"]["J1"]["phase"] != 0]
            return switches[0] - 1, runner.summary()

    def test_same_scenario_different_controllers(self):
        fixed, fixed_summary = self.first_green_length(create_controller(ControllerConfig()))
        extended, extended_summary = self.first_green_length(ExtendGreenTo45(ControllerConfig()))
        self.assertEqual(fixed, 30)        # netconvert static program: 30 s green
        self.assertEqual(extended, 45)     # controller held the first green to 45 s
        self.assertEqual(fixed_summary["controller_commands_applied"], 0)
        self.assertGreater(extended_summary["controller_commands_applied"], 0)
        self.assertEqual(extended_summary["teleports_started"], 0)


if __name__ == "__main__":
    unittest.main()
