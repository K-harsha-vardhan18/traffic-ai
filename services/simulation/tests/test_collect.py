"""Lane signals, road facts and data collection for forecasting (decision 0016, plan step 18)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation.backend import TraCIBackend, binary, lane_facts, signal_facts
from traffic_simulation.collect import CONTROLLERS as COLLECTED, RandomGreenController, collect, collect_run, main
from traffic_simulation.controllers import CONTROLLERS, ControllerConfig, SignalState, Snapshot, validate_commands
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import HeldOutSeedError, require_development, seeds
from traffic_simulation.sensors import (
    LaneSignal, SensorSystem, check_signal_observation, lane_signal, place_detectors, signal_validator)

RUN = "00000000-0000-4000-8000-000000000001"
HAS_SCHEMA = importlib.util.find_spec("jsonschema") is not None


class LaneSignals(unittest.TestCase):
    def test_colour_of_a_lane(self):
        for characters, expected in {"GGg": "green", "rrG": "green", "ryr": "yellow", "Yr": "yellow", "yg": "green",
                                     "rrr": "red", "": "red"}.items():
            self.assertEqual(lane_signal(characters), expected, characters)

    def rows(self, states):
        """One signal state per 1 s step for a junction with the lanes A, A, B."""
        rows = []
        system = SensorSystem(RUN, place_detectors({"A": "J1", "B": "J1"}, {"A": 100.0, "B": 100.0}), {"J1": ["A", "A", "B"]},
                              1, emit_signal=rows.append)
        idle = {f"{lane}:{position}": {"passed_speeds_mps": [], "occupancy_percent": 0.0}
                for lane in "AB" for position in ("stop", "advance")}
        for time, state in enumerate(states, start=1):
            system.add_step(time, idle, {"J1": state})
        return [(r["simulation_time_s"], r["lane_id"], r["signal"], r["time_in_signal_s"]) for r in rows]

    def test_time_since_the_last_change(self):
        # Lane A turns green in the fourth step, that is at t = 3 s; G to g is not a change of colour.
        states = ["rrG"] * 3 + ["Grr"] * 3 + ["grr"] * 3 + ["yyr"]
        self.assertEqual(self.rows(states), [(5, "A", "green", 2), (5, "B", "red", 2), (10, "A", "yellow", 1), (10, "B", "red", 7)])

    @unittest.skipUnless(HAS_SCHEMA, "Install simulation dependencies")
    def test_contract(self):
        row = {"schema_version": "1.0.0", "run_id": RUN, "lane_id": "A", "intersection_id": "J1",
               "simulation_time_s": 5.0, "signal": "red", "time_in_signal_s": 5.0}
        validate = signal_validator()
        validate(row)
        with self.assertRaises(ValueError):
            check_signal_observation(row | {"time_in_signal_s": 5.5})
        for change in ({"signal": "blue"}, {"remaining_s": 3}, {"time_in_signal_s": -1}):
            with self.subTest(change), self.assertRaises(Exception):
                validate(row | change)


class RoadFacts(unittest.TestCase):
    def test_feeding_lanes_from_the_compiled_network(self):
        network = ET.fromstring("""<net>
            <edge id="W_J1" from="W" to="J1"><lane id="W_J1_0" length="90.5"/></edge>
            <edge id="N_J1" from="N" to="J1"><lane id="N_J1_0" length="80"/></edge>
            <edge id="J1_J2" from="J1" to="J2"><lane id="J1_J2_0" length="100"/></edge>
            <edge id="J2_E" from="J2" to="E"><lane id="J2_E_0" length="70"/></edge>
            <connection from="W_J1" to="J1_J2" fromLane="0" toLane="0" dir="s"/>
            <connection from="N_J1" to="J1_J2" fromLane="0" toLane="0" dir="l"/>
            <connection from=":J1_0" to="J1_J2" fromLane="0" toLane="0" dir="s"/>
            <connection from="J1_J2" to="J2_E" fromLane="0" toLane="0" dir="s"/></net>""")
        incoming = [(lane, edge) for edge in network.findall("edge") if edge.get("to") in ("J1", "J2") for lane in edge]
        self.assertEqual(lane_facts(network, incoming), {
            "J1_J2_0": {"intersection_id": "J2", "length_m": 100.0, "fed_by": [
                {"lane_id": "N_J1_0", "movement": "left"}, {"lane_id": "W_J1_0", "movement": "straight"}],
                        "movements": ["straight"]},
            "N_J1_0": {"intersection_id": "J1", "length_m": 80.0, "fed_by": [], "movements": ["left"]},
            "W_J1_0": {"intersection_id": "J1", "length_m": 90.5, "fed_by": [], "movements": ["straight"]}})


class SignalFacts(unittest.TestCase):
    NETWORK = """<net>
        <tlLogic id="J1"><phase duration="30" state="Ggr"/><phase duration="3" state="yyr"/><phase duration="9" state="rrG"/></tlLogic>
        <connection from="W" to="E" fromLane="0" toLane="0" dir="s" tl="J1" linkIndex="0"/>
        <connection from="W" to="N" fromLane="0" toLane="1" dir="l" tl="J1" linkIndex="1"/>
        <connection from="S" to="N" fromLane="0" toLane="0" dir="s" tl="J1" linkIndex="2"/>
        <connection from="S" to="E" fromLane="0" toLane="0" dir="r"/></net>"""

    def test_phases_and_movements(self):
        # Half of W's cars go elsewhere, over another lane; on this lane the rest is 4 to 1.
        facts = signal_facts(ET.fromstring(self.NETWORK), {"W": {"E": .4, "N": .1, "X": .5}})
        self.assertEqual(facts, {"J1": {
            "phases": [{"state": "Ggr", "duration_s": 30}, {"state": "yyr", "duration_s": 3}, {"state": "rrG", "duration_s": 9}],
            "movements": [{"lane_id": "W_0", "exit_lane_id": "E_0", "movement": "straight", "share": .8},
                          {"lane_id": "W_0", "exit_lane_id": "N_1", "movement": "left", "share": .2},
                          {"lane_id": "S_0", "exit_lane_id": "N_0", "movement": "straight", "share": 0.0}]}})

    def test_a_character_without_a_movement_is_refused(self):
        with self.assertRaisesRegex(ValueError, "J1"):
            signal_facts(ET.fromstring(self.NETWORK.replace('linkIndex="1"', 'linkIndex="3"')), {})


class RandomGreens(unittest.TestCase):
    @staticmethod
    def lengths(seed, greens=200, config=ControllerConfig()):
        controller, drawn = RandomGreenController(config, seed), []
        for n in range(greens):
            # First decision 3 s into the green, a second one later, then yellow.
            for state, spent in (("Gr", 3.0), ("Gr", 8.0), ("yr", 1.0)):
                snapshot = Snapshot(0.0, {"J1": SignalState("J1", 0, state, spent, 1.0)}, {})
                commands = validate_commands(controller.decide(snapshot), snapshot, config)
                if spent == 3.0:
                    drawn.append(commands[0].remaining_s + spent)
                elif commands:
                    raise AssertionError("a green phase gets its length only once")
        return drawn

    def test_every_green_gets_one_length_from_the_seed(self):
        lengths = self.lengths(1001)
        self.assertEqual(lengths, self.lengths(1001))
        self.assertNotEqual(lengths, self.lengths(1002))
        self.assertTrue(all(10 <= x <= 60 for x in lengths))
        self.assertLess(min(lengths), 15)
        self.assertGreater(max(lengths), 55)

    def test_it_stays_inside_the_controllers_limits(self):
        lengths = self.lengths(1001, config=ControllerConfig(min_green_s=20, max_green_s=30))
        self.assertEqual((min(lengths), max(lengths)), (20, 30))
        with self.assertRaises(ValueError):
            RandomGreenController(ControllerConfig(min_green_s=5, max_green_s=8), 1001)

    def test_it_cannot_be_chosen_for_ordinary_runs(self):
        self.assertNotIn("random_green", CONTROLLERS)
        self.assertEqual(set(COLLECTED), {"fixed_time", "random_green"})


class OnlyDevelopmentSeeds(unittest.TestCase):
    def test_guard(self):
        require_development(seeds("train") + seeds("tuning"))
        require_development([])
        for refused in (*seeds("test"), 42, 0, 1000, 1031, 2011):
            with self.subTest(refused), self.assertRaisesRegex(HeldOutSeedError, str(refused)):
                require_development([1001, refused])

    def test_collection_refuses_before_creating_anything(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "runs"
            self.assertEqual(main(["--output", str(output), "--seeds", "1001", "9001"]), 1)
            with self.assertRaises(HeldOutSeedError):
                collect(output, [1001, 42])
            with self.assertRaises(HeldOutSeedError):
                collect_run(load_scenario("varied", seed=9020), "fixed_time", output)
            self.assertFalse(output.exists())


class SumoCheck(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None or not HAS_SCHEMA:
            self.skipTest("Install simulation dependencies")

    def test_signals_agree_with_sumo_for_both_controllers(self):
        config = load_scenario("varied", seed=1001, duration=400)
        for name in COLLECTED:
            rows, phases, greens = [], {}, set()
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                backend = TraCIBackend(directory)

                def after_step(runner, data, signals, observations):
                    phases[runner.time] = {j: (s["state"], s["spent"]) for j, s in data["signals"].items()}

                runner = Runner(config, backend, lambda row: None, run_id=RUN, controller=COLLECTED[name](config),
                                after_step=after_step, emit_signal=rows.append)
                try:
                    runner.start()
                    while runner.state == "running":
                        runner.step()
                finally:
                    runner.stop()
                self.assertEqual(len(rows), 12 * 80)
                validate, timed = signal_validator(), 0
                for row in rows:
                    validate(row)
                    state, spent = phases[row["simulation_time_s"]][row["intersection_id"]]
                    mine = [c for c, lane in zip(state, backend.signal_lanes[row["intersection_id"]]) if lane == row["lane_id"]]
                    self.assertEqual(row["signal"], "green" if "G" in mine else "yellow" if "y" in mine else "red")
                    if row["signal"] != "red":          # a red lasts several phases; green and yellow are one
                        self.assertEqual(row["time_in_signal_s"], spent, row)
                        timed += 1
                self.assertGreater(timed, 300)
                # How long each green was: 30 s for fixed signals, many lengths for random ones.
                for (earlier, now) in zip(list(phases.values()), list(phases.values())[1:]):
                    for junction, (state, spent) in earlier.items():
                        if "G" in state and now[junction][0] != state:
                            greens.add(spent)
                self.assertEqual((runner.teleports, runner.collisions), (0, 0))
                if name == "fixed_time":
                    self.assertEqual(greens, {30})
                else:
                    self.assertGreater(len(greens), 8)
                    self.assertTrue(all(10 <= x <= 60 for x in greens), greens)

    def test_a_collected_run_keeps_only_what_forecasting_may_read(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "runs"
            collect(output, [1001], duration=60)
            self.assertEqual(sorted(p.name for p in output.iterdir()), ["1001-fixed_time", "1001-random_green"])
            for run in output.iterdir():
                self.assertEqual({p.name for p in run.iterdir()}, {"metadata.json", "detectors.jsonl", "signals.jsonl", "summary.json"})
                metadata, summary = (json.loads((run / name).read_text()) for name in ("metadata.json", "summary.json"))
                controller = run.name.split("-")[1]
                self.assertEqual((metadata["config"]["controller"]["type"], summary["controller"]), (controller, controller))
                self.assertEqual((metadata["config"]["seed"], summary["status"]), (1001, "completed"))
                signals = metadata["signals"]
                self.assertEqual(sorted(signals), ["J1", "J2", "J3"])
                self.assertTrue(all(len(p["state"]) == len(s["movements"]) for s in signals.values() for p in s["phases"]))
                self.assertEqual({m["exit_lane_id"]: round(m["share"], 6) for m in signals["J1"]["movements"] if m["lane_id"] == "N1_J1_0"},
                                 {"J1_W_0": .333333, "J1_S1_0": .333333, "J1_J2_0": .333333})
                facts = metadata["lanes"]
                self.assertEqual(len(facts), 12)
                self.assertEqual({f["lane_id"]: f["movement"] for f in facts["J1_J2_0"]["fed_by"]},
                                 {"W_J1_0": "straight", "N1_J1_0": "left", "S1_J1_0": "right"})
                self.assertEqual(sum(not f["fed_by"] for f in facts.values()), 8)
            with self.assertRaises(FileExistsError):
                collect(output, [1001], duration=60)

    def test_exact_runs_also_keep_the_true_values(self):
        with tempfile.TemporaryDirectory() as directory:
            plain, exact = Path(directory) / "plain", Path(directory) / "exact"
            config = load_scenario("medium", seed=1001, duration=60)
            collect_run(config, "fixed_time", plain)
            collect_run(config, "fixed_time", exact, exact=True)
            self.assertEqual({p.name for p in exact.iterdir()} - {p.name for p in plain.iterdir()}, {"updates.jsonl", "full_roads.json"})
            for name in ("metadata.json", "detectors.jsonl", "signals.jsonl", "summary.json"):      # the run is the same
                self.assertEqual((plain / name).read_bytes(), (exact / name).read_bytes(), name)
            updates = [json.loads(line) for line in (exact / "updates.jsonl").read_text(encoding="utf-8").splitlines()]
            full_roads = json.loads((exact / "full_roads.json").read_text(encoding="utf-8"))
        self.assertEqual([u["simulation_time_s"] for u in updates], list(range(1, 61)))
        self.assertGreater(max(lane["queue_length_vehicles"] for lane in updates[-1]["lanes"]), 0)
        self.assertEqual(set(full_roads["cars_when_full"]), {lane["lane_id"] for lane in updates[-1]["lanes"]})
        self.assertEqual(full_roads["format"], "traffic-ai/full-roads@1")

    def test_cli_writes_signals_jsonl(self):
        from traffic_simulation.__main__ import main as simulate
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            self.assertEqual(simulate(["--scenario", "low", "--duration", "63", "--output", str(output)]), 0)
            rows = [json.loads(line) for line in (output / "signals.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(json.loads((output / "metadata.json").read_text())["lanes"]), 12)
        self.assertEqual((len(rows), rows[-1]["simulation_time_s"]), (12 * 12, 60))
        first = {r["lane_id"]: LaneSignal(r["signal"], r["time_in_signal_s"]) for r in rows[:12]}
        self.assertEqual((first["W_J1_0"], first["N1_J1_0"]), (LaneSignal("green", 5), LaneSignal("red", 5)))


if __name__ == "__main__":
    unittest.main()
