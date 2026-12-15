"""The baseline controllers (decision 0020, plan step 22)."""
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest

from traffic_simulation import baselines
from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.baselines import (
    GRID_KEYS, SETTINGS_FILE, Junction, saturation_vph, settings_of, signal_program, webster_greens)
from traffic_simulation.controllers import (
    CONTROLLERS, ControllerConfig, GreenDurationCommand, NetworkInfo, SignalState, Snapshot, controller_catalog,
    create_controller, validate_commands)
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import average_lane_vph, drawn_demand, load_scenario, parse_scenario, scheduled_vehicles
from traffic_simulation.scenario import SCENARIO_DIR
from traffic_simulation.seeds import seeds
from traffic_simulation.sensors import LaneSensors, QueueEstimate, SensorReport

BASELINES = ("actuated", "max_pressure", "reactive", "webster")


def movement(lane, share, exit_lane="out"):
    return {"lane_id": lane, "exit_lane_id": exit_lane, "movement": "straight", "share": share}


# A main road A (leads to C, which has sensors) and a side road B, of which a third turns left.
FACTS = {"J1": {"phases": [{"state": s, "duration_s": d} for s, d in
                           (("Grr", 30), ("yrr", 3), ("rrr", 2), ("rGg", 30), ("ryy", 3), ("rrr", 2))],
                "movements": [movement("A", 1.0, "C"), movement("B", 2 / 3), movement("B", 1 / 3)]}}
NETWORK = NetworkInfo({"A": "J1", "B": "J1"}, signals=FACTS, average_vph={"A": 600, "B": 300})


def snapshot(phase=0, spent=20.0, queues=None, left=None, vehicles=None):
    """``queues``/``vehicles``/``left``: per lane; ``left``: cars over the stop line in the last interval."""
    states = [p["state"] for p in FACTS["J1"]["phases"]]
    signal = SignalState("J1", phase, states[phase], spent, 5.0)
    if queues is None:
        return Snapshot(100.0, {"J1": signal}, {"A": "J1", "B": "J1"})
    report = lambda count: SensorReport(count, 0.0, 10.0 if count else None)
    return Snapshot(100.0, {"J1": signal}, {"A": "J1", "B": "J1"}, 100.0,
                    {lane: LaneSensors(report((left or {}).get(lane, 0)), report(0)) for lane in "ABC"},
                    {lane: QueueEstimate((vehicles or queues).get(lane, 0), queues.get(lane, 0)) for lane in "ABC"})


def controller(name, network=NETWORK, **settings):
    item = create_controller(ControllerConfig(type=name, settings=settings))
    item.reset(network)
    return item


def decision(item, **situation):
    """'switch', 'keep', or the seconds of green still to come."""
    snap = snapshot(**situation)
    command, = validate_commands(item.decide(snap), snap, item.config)
    return {0.0: "switch", 6.0: "keep"}.get(command.remaining_s, command.remaining_s)


class Registry(unittest.TestCase):
    def test_all_five_can_be_chosen(self):
        self.assertEqual(sorted(CONTROLLERS), sorted((*BASELINES, "fixed_time")))
        self.assertTrue(all(len(entry["description"]) > 20 for entry in controller_catalog()))
        for name in CONTROLLERS:
            self.assertEqual(load_scenario("varied", controller_type=name).controller.type, name)
        text = (SCENARIO_DIR / "low.yaml").read_text(encoding="utf-8").replace("type: fixed_time", "type: reactive")
        self.assertEqual(parse_scenario(text).controller.type, "reactive")

    def test_a_name_can_only_be_used_once(self):
        with self.assertRaisesRegex(ValueError, "taken"):
            baselines.register(type("Again", (baselines.WebsterController,), {}))

    def test_settings(self):
        self.assertEqual(settings_of(ControllerConfig()), {})
        own = {"queue_gone_at": 1, "busy_from": 3}
        self.assertEqual(settings_of(ControllerConfig("reactive", settings=own)), own)
        for config in (ControllerConfig("reactive", settings={"queue_gone_at": 1}), ControllerConfig("fixed_time", settings={"x": 1}),
                       ControllerConfig("webster", settings={"traffic_factor": -1}), ControllerConfig("webster", settings={"traffic_factor": True}),
                       ControllerConfig("webster", settings={"traffic_factor": float("nan")})):
            with self.subTest(config), self.assertRaises(ValueError):
                settings_of(config)
        with self.assertRaises(ValueError):
            load_scenario("low", controller_type="reactive", controller_settings={"gain": 1})

    def test_the_committed_settings_come_from_the_tuning_seeds(self):
        from traffic_simulation.tune import GRID, combinations
        document = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        self.assertEqual({name: set(grid) for name, grid in GRID.items()}, GRID_KEYS)
        self.assertEqual(document["tuned_on"], {"scenario_id": "varied", "seeds": seeds("tuning"), "duration_s": 3600, "measure": "mean_delay_s"})
        for name, grid in GRID.items():
            tried = document["tried"][name]
            self.assertEqual([r["settings"] for r in tried], combinations(grid))
            best = min(tried, key=lambda r: r["mean_delay_s"])
            self.assertEqual(document["settings"][name], best["settings"])
            self.assertEqual(settings_of(ControllerConfig(name)), best["settings"])
        scores = {row["controller"]: row for row in document["tuning_scores"]}
        self.assertEqual(set(scores), set(CONTROLLERS))
        self.assertEqual({(row["runs"], row["collisions"], row["teleports"]) for row in scores.values()}, {(10, 0, 0)})


class Webster(unittest.TestCase):
    def test_saturation(self):
        self.assertAlmostEqual(saturation_vph(0), 1512)
        # 29 s after the start delay: 2 cars at 0.42 per second, then 24.2 s at 0.19 per second.
        self.assertAlmostEqual(saturation_vph(1 / 3), 3600 * (2 + .19 * (29 - 2 / .42)) / 29)
        self.assertAlmostEqual(saturation_vph(1), 3600 * .19)
        self.assertLess(saturation_vph(.01), 1512 + 1e-9)

    def test_green_times_by_hand(self):
        # Needed shares: 600 / 1512 = 0.397 and 300 / 820 = 0.366. Lost per cycle: 2 x (3 + 2 + 1) = 12 s.
        # Cycle: (1.5 x 12 + 5) / (1 - 0.763) = 96.9 s, so 84.9 s of green to share, plus 1 s start delay each.
        junction = Junction(FACTS["J1"])
        self.assertEqual(webster_greens(junction, {"A": 600, "B": 300}, 5, 60), {0: 45, 3: 42})
        self.assertEqual(webster_greens(junction, {"A": 600, "B": 300}, 5, 30), {0: 30, 3: 28})      # same split, shorter
        self.assertEqual(webster_greens(junction, {"A": 600, "B": 5}, 10, 60)[3], 10)
        self.assertEqual(webster_greens(junction, {"A": 3000, "B": 1600}, 5, 60), {0: 60, 3: 59})    # more than fits
        self.assertEqual(len(set(webster_greens(junction, {}, 5, 60).values())), 1)                   # no traffic at all

    def test_each_green_gets_its_length_once(self):
        item = controller("webster", traffic_factor=1.0)
        self.assertEqual(decision(item, spent=3.0), 42.0)
        self.assertEqual(item.decide(snapshot(spent=8.0)), [])
        self.assertEqual(item.decide(snapshot(phase=1, spent=2.0)), [])
        self.assertEqual(decision(item, phase=3, spent=5.0), 37.0)
        self.assertEqual(item.decide(snapshot(phase=5, spent=1.0)), [])
        self.assertEqual(decision(item, spent=5.0), 40.0)

    def test_the_factor_is_a_margin(self):
        self.assertGreater(sum(controller("webster", traffic_factor=1.2).greens["J1"].values()),
                           sum(controller("webster", traffic_factor=1.0).greens["J1"].values()))

    def test_average_traffic(self):
        medium = average_lane_vph(load_scenario("medium"))
        # 600 per entry. J1_J2 carries W's cars and a third of those of N1 and S1.
        self.assertEqual((medium["W_J1_0"], medium["N1_J1_0"]), (600, 600))
        self.assertAlmostEqual(medium["J1_J2_0"], 600 + 2 * 200)
        self.assertAlmostEqual(medium["J2_J1_0"], 600 + 4 * 200)
        # The seed does not matter, and the average fits what the training seeds really drew.
        self.assertEqual(average_lane_vph(load_scenario("varied", seed=1001)), average_lane_vph(load_scenario("varied", seed=1030)))
        for duration in (3600, 600):                # in a short run, the peak covers most of the time
            configs = [load_scenario("varied", seed=seed, duration=duration) for seed in seeds("train")]
            drawn = sum(len(scheduled_vehicles(c)) for c in configs) / len(configs) / len(drawn_demand(configs[0]).base_vph)
            self.assertAlmostEqual(average_lane_vph(configs[0])["W_J1_0"] / (drawn * 3600 / duration), 1, delta=0.1, msg=duration)


class Reactive(unittest.TestCase):
    def test_when_it_keeps_and_when_it_switches(self):
        item = controller("reactive", queue_gone_at=0, busy_from=2)
        for expected, situation in (("switch", dict(queues={"B": 3})),
                                    ("keep", dict(queues={"A": 1, "B": 30})),                 # its queue comes first
                                    ("keep", dict(queues={"B": 3}, left={"A": 2})),           # cars keep coming
                                    ("switch", dict(queues={"B": 3}, left={"A": 1})),
                                    ("keep", dict(queues={"B": 0.5})),                        # nobody waits
                                    ("keep", dict(queues={})),
                                    ("switch", dict(phase=3, queues={"A": 1})),
                                    ("keep", dict(phase=3, queues={"A": 9, "B": 1}))):
            with self.subTest(situation):
                self.assertEqual(decision(item, **situation), expected)
        self.assertEqual(decision(controller("reactive", queue_gone_at=2, busy_from=2), queues={"A": 2, "B": 1}), "switch")


class MaxPressure(unittest.TestCase):
    def test_pressure_by_hand(self):
        item = controller("max_pressure", shortest_green_s=10, switch_factor=2)
        snap = snapshot(queues={}, vehicles={"A": 10, "B": 10, "C": 4})
        self.assertAlmostEqual(item.pressure(snap, item.junctions["J1"], 0), .42 * (10 - 4))
        self.assertAlmostEqual(item.pressure(snap, item.junctions["J1"], 3), .19 * 10)         # nothing known behind B
        full = snapshot(queues={}, vehicles={"A": 10, "B": 1, "C": 30})
        self.assertEqual(item.pressure(full, item.junctions["J1"], 0), 0)                      # no room ahead

    def test_when_it_switches(self):
        item = controller("max_pressure", shortest_green_s=10, switch_factor=2)
        # B's pressure is 0.19 per car, A's 0.42: twice A's 5 cars are 4.2, that is 22.1 cars on B.
        self.assertEqual(decision(item, queues={"A": 5, "B": 22}), "keep")
        self.assertEqual(decision(item, queues={"A": 5, "B": 23}), "switch")
        self.assertEqual(decision(item, queues={"A": 5, "B": 23}, spent=9.0), "keep")          # too short
        self.assertEqual(decision(item, queues={"A": 5, "B": 6, "C": 5}), "switch")            # A's road ahead is full
        self.assertEqual(decision(item, queues={}), "keep")


class Limits(unittest.TestCase):
    def test_shortest_and_longest_green(self):
        item = controller("reactive", queue_gone_at=0, busy_from=2)
        self.assertEqual(decision(item, queues={"B": 3}, spent=4.0), "keep")
        strict = create_controller(ControllerConfig("reactive", min_green_s=15, settings=item.config.settings))
        strict.reset(NETWORK)
        self.assertEqual(decision(strict, queues={"B": 3}, spent=4.0), 11.0)        # at least the shortest green
        self.assertEqual(decision(item, queues={"B": 3}, spent=5.0), "switch")
        self.assertEqual(decision(item, queues={"A": 9}, spent=57.0), 3.0)
        self.assertEqual(decision(item, queues={"A": 9}, spent=60.0), "switch")

    def test_without_sensor_data_the_green_goes_on(self):
        for name, settings in (("reactive", dict(queue_gone_at=0, busy_from=2)), ("max_pressure", dict(shortest_green_s=10, switch_factor=2))):
            self.assertEqual(decision(controller(name, **settings)), "keep")

    def test_yellow_and_all_red_are_never_touched(self):
        for name in ("reactive", "max_pressure", "webster"):
            item = create_controller(ControllerConfig(type=name))
            item.reset(NETWORK)
            for phase in (1, 2, 4, 5):
                self.assertEqual(item.decide(snapshot(phase=phase, spent=1.0, queues={"A": 5, "B": 5})), [])

    def test_every_command_is_safe_in_any_situation(self):
        rng, seen = random.Random(22), set()
        for name in ("reactive", "max_pressure", "webster"):
            for low, high in ((5, 60), (15, 20), (7, 7)):
                item = create_controller(ControllerConfig(type=name, min_green_s=low, max_green_s=high))
                item.reset(NETWORK)
                for _ in range(400):
                    lanes = {lane: rng.choice((0, rng.uniform(0, 40))) for lane in "ABC"}
                    snap = snapshot(phase=rng.choice((0, 0, 1, 3, 3)), spent=rng.randint(1, high if name != "webster" else low),
                                    queues=lanes, left={lane: rng.randint(0, 4) for lane in "AB"})
                    for command in validate_commands(item.decide(snap), snap, item.config):
                        seen.add((name, command.remaining_s == 0))
        self.assertIn(("reactive", True), seen)
        self.assertIn(("max_pressure", False), seen)

    def test_facts_are_required(self):
        for name in ("reactive", "max_pressure", "webster"):
            with self.assertRaisesRegex(ValueError, "phases"):
                create_controller(ControllerConfig(type=name)).reset(NetworkInfo({"A": "J1"}))


class ActuatedProgram(unittest.TestCase):
    def test_only_for_actuated(self):
        self.assertIsNone(signal_program(ControllerConfig()))
        self.assertIsNone(signal_program(ControllerConfig("reactive")))
        settings = {"shortest_green_s": 10, "longest_gap_s": 2.5}
        self.assertEqual(signal_program(ControllerConfig("actuated", settings=settings)),
                         {"shortest_green_s": 10, "longest_green_s": 60, "longest_gap_s": 2.5})
        self.assertEqual(signal_program(ControllerConfig("actuated", min_green_s=12, settings=settings))["shortest_green_s"], 12)
        with self.assertRaises(ValueError):
            signal_program(ControllerConfig("actuated", max_green_s=40.5, settings=settings))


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
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def simulate(self, name, scenario="medium", duration=300, backend_type=TraCIBackend, seed=None):
        """(signal states per second and intersection, demand file, runner)."""
        config = load_scenario(scenario, duration=duration, controller_type=name, seed=seed)
        with tempfile.TemporaryDirectory() as directory:
            states = []
            runner = Runner(config, backend_type(directory), lambda row: None,
                            after_step=lambda runner, data, *_: states.append({j: s["state"] for j, s in data["signals"].items()}))
            try:
                runner.start()
                settings = runner.backend.metadata["controller_settings"]
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
            self.assertEqual(settings, settings_of(config.controller))
            return states, (Path(directory) / "demand.rou.xml").read_bytes(), runner

    @staticmethod
    def phases(states, junction):
        """(state, seconds) in order; without the last phase, which the end of the run cut short."""
        result = []
        for state in (s[junction] for s in states):
            if result and result[-1][0] == state:
                result[-1][1] += 1
            else:
                result.append([state, 1])
        return result[:-1]

    def test_every_controller_is_safe_and_gets_the_same_traffic(self):
        traffic, lengths = {}, {}
        for scenario, seed in (("medium", None), ("varied", 1001)):
            for name in sorted(CONTROLLERS):
                with self.subTest(name, scenario=scenario):
                    states, demand, runner = self.simulate(name, scenario, seed=seed)
                    self.assertEqual((runner.teleports, runner.collisions, runner.state), (0, 0, "completed"))
                    traffic.setdefault(scenario, set()).add(demand)
                    for junction in ("J1", "J2", "J3"):
                        phases = self.phases(states, junction)
                        self.assertGreater(len(phases), 9)
                        for k, (state, seconds) in enumerate(phases):
                            if "G" in state:
                                self.assertTrue(5 <= seconds <= 60, (name, junction, state, seconds))
                                lengths.setdefault(name, set()).add(seconds)
                                # Always the same order: green, yellow for the same movements, all-red.
                                if k + 2 < len(phases):
                                    self.assertEqual(phases[k + 1], [state.replace("G", "y").replace("g", "y"), 3])
                                    self.assertEqual(phases[k + 2], ["r" * len(state), 2])
                            else:
                                self.assertIn(seconds, (2, 3))
        self.assertEqual({scenario: len(files) for scenario, files in traffic.items()}, {"medium": 1, "varied": 1})
        self.assertEqual(lengths["fixed_time"], {30})
        for name in ("reactive", "max_pressure", "actuated"):       # these react to the traffic
            self.assertGreater(len(lengths[name]), 3, name)

    def test_decisions_do_not_depend_on_exact_values(self):
        for name in ("reactive", "max_pressure", "webster"):
            with self.subTest(name):
                self.assertEqual(self.simulate(name, duration=200)[0], self.simulate(name, duration=200, backend_type=ScrambledBackend)[0])

    def test_low_and_high(self):
        for scenario in ("low", "high"):
            for name in BASELINES:
                with self.subTest(name, scenario=scenario):
                    _, _, runner = self.simulate(name, scenario, duration=120)
                    self.assertEqual((runner.teleports, runner.collisions, runner.state), (0, 0, "completed"))


if __name__ == "__main__":
    unittest.main()
