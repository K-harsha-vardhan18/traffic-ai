"""The predictive controller (decisions 0021-0023, plan steps 23-25): what it knows, that it never stops a run,
and real SUMO runs."""
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

import numpy as np

from traffic_optimization import controller as controller_module
from traffic_optimization.controller import ERRORS_KEPT, PredictiveController
from traffic_optimization.planner import Planner
from traffic_simulation.__main__ import main as simulate_main
from traffic_simulation import scenario as scenario_module
from traffic_simulation.network import route_choices
from traffic_simulation.backend import TraCIBackend, binary
from traffic_simulation.baselines import settings_of
from traffic_simulation.compare import RedWatch
from traffic_simulation.fullroads import FullRoads
from traffic_simulation.controllers import (
    CONTROLLERS, ControllerConfig, NetworkInfo, SignalState, Snapshot, all_controllers, create_controller, is_green_state,
    validate_commands)
from traffic_simulation.network import NetworkSpec
from traffic_simulation.runner import Runner
from traffic_simulation.scenario import load_scenario
from traffic_simulation.seeds import HeldOutSeedError
from traffic_simulation.sensors import LaneSensors, LaneSignal, QueueEstimate, SensorReport

SETTINGS = {"long_wait_weight": 0.5, "horizon_s": 60, "shortest_green_s": 5, "longest_red_s": 120, "forecast": "expected"}
STATES = ["Gr", "yr", "rr", "rG", "ry", "rr"]
LANES = {"A_J1_0": {"intersection_id": "J1", "length_m": 260.0, "fed_by": []}, "B_J1_0": {"intersection_id": "J1", "length_m": 260.0, "fed_by": []}}
NETWORK = NetworkInfo(
    {lane: "J1" for lane in LANES}, lanes=LANES, spec=NetworkSpec(),
    signals={"J1": {"phases": [{"state": s, "duration_s": d} for s, d in zip(STATES, (30, 3, 2, 30, 3, 2))],
                    "movements": [{"lane_id": lane, "exit_lane_id": "out", "movement": "straight", "share": 1.0} for lane in LANES]}})


def controller(network=NETWORK, **settings):
    item = create_controller(ControllerConfig("predictive", settings={**SETTINGS, **settings}))
    item.reset(network)
    return item


def snapshot(time_s, arrived=(0, 0), left=(0, 0), vehicles=(0, 0), queue=None, phase=0, spent=20.0):
    green = [STATES[phase][k] == "G" for k in (0, 1)]
    report = lambda count: SensorReport(count, 10.0, 8.0 if count else None)
    by_lane = lambda values: dict(zip(LANES, values))
    return Snapshot(time_s, {"J1": SignalState("J1", phase, STATES[phase], spent, 10.0)}, {}, time_s,
                    by_lane([LaneSensors(stop=report(l), advance=report(a)) for l, a in zip(left, arrived)]),
                    by_lane([QueueEstimate(v, float(q)) for v, q in zip(vehicles, queue or vehicles)]),
                    by_lane([LaneSignal("green" if g else "red", spent) for g in green]))


class Registration(unittest.TestCase):
    def test_it_is_found_without_being_built_in(self):
        self.assertNotIn("predictive", CONTROLLERS)
        self.assertIs(all_controllers()["predictive"], PredictiveController)
        self.assertEqual(set(all_controllers()) - set(CONTROLLERS), {"predictive"})

    def test_settings(self):
        self.assertEqual(settings_of(ControllerConfig("predictive", settings=SETTINGS)), SETTINGS)
        self.assertEqual(set(settings_of(ControllerConfig("predictive"))), set(SETTINGS))       # the committed ones
        for change in ({"forecast": "perfect"}, {"horizon_s": 30}, {"horizon_s": 75.5}, {"long_wait_weight": -1},
                       {"longest_red_s": "long"}, {"shortest_green_s": True}, {"other": 1}):
            with self.subTest(change), self.assertRaises(ValueError):
                settings_of(ControllerConfig("predictive", settings={**SETTINGS, **change}))
        with self.assertRaises(ValueError):                             # a mistake is found before SUMO starts
            load_scenario("low", controller_type="predictive", controller_settings={"horizon_s": 60})

    def test_it_must_decide_with_every_sensor_report(self):
        item = create_controller(ControllerConfig("predictive", interval_s=10, settings=SETTINGS))
        with self.assertRaises(ValueError):
            item.reset(NETWORK)
        item = controller()
        item.decide(snapshot(5))
        self.assertEqual(item.decide(snapshot(15)), [])                 # the report of 10 s is missing
        self.assertEqual(item.fallbacks, 1)
        self.assertIn("ValueError", item.errors[0]["error"])

    def test_test_seeds_are_refused(self):
        config = load_scenario("varied", seed=9001, controller_type="predictive")
        with self.assertRaises(HeldOutSeedError):
            Runner(config, None, None)
        self.assertEqual(Runner(config, None, None, final_test=True).state, "created")      # plan step 28
        Runner(load_scenario("varied", seed=9001, controller_type="reactive"), None, None)
        Runner(load_scenario("varied", seed=42, controller_type="predictive"), None, None)


class WhatItKnows(unittest.TestCase):
    def test_no_sensor_data_no_decision(self):
        self.assertEqual(controller().decide(Snapshot(0, {}, {})), [])

    def test_how_long_the_first_car_has_waited(self):
        item = controller()
        # Two cars in the first interval, one in the third; 240 m at 12 m/s take 20 s.
        for time_s, arrived in ((5, (2, 0)), (10, (0, 0)), (15, (1, 0))):
            item.decide(snapshot(time_s, arrived, vehicles=(3, 0)))
        for time_s in range(20, 65, 5):
            item.decide(snapshot(time_s, vehicles=(3, 0)))
        self.assertEqual(item.first_car_waits_s(snapshot(60, vehicles=(3, 0))).tolist(), [60 - 20, 0])
        self.assertEqual(item.first_car_waits_s(snapshot(60, vehicles=(2, 0))).tolist(), [60 - 20, 0])      # the second one
        self.assertEqual(item.first_car_waits_s(snapshot(60, vehicles=(1, 0))).tolist(), [60 - 10 - 20, 0]) # the third one
        self.assertEqual(item.first_car_waits_s(snapshot(60)).tolist(), [0, 0])

    def test_how_long_a_road_with_a_waiting_car_is_red(self):
        item = controller()
        red = lambda: item._red_s["B_J1_0"]
        item.decide(snapshot(5))
        self.assertEqual(red(), 0)                                      # red, but nobody waits
        item.decide(snapshot(10, vehicles=(0, 1)))
        self.assertEqual(red(), 5)
        item.decide(snapshot(15, vehicles=(0, 0)))                      # an estimate may flicker
        self.assertEqual(red(), 10)
        item.decide(snapshot(20, vehicles=(0, 2), phase=1, spent=2))    # yellow for A, still red for B
        self.assertEqual(red(), 15)
        item.decide(snapshot(25, vehicles=(0, 2), phase=3, spent=1))
        self.assertEqual(red(), 0)

    def test_the_last_minute_is_used_where_there_is_no_forecast(self):
        item = controller()                                             # not the network of the model
        self.assertIsNone(controller(replace(NETWORK, spec=NetworkSpec(id="other", rows=3, columns=4))).forecaster)
        self.assertIsNone(controller(forecast="last_minute").forecaster)
        item.forecaster = None
        for k in range(1, 15):                                          # 70 s; the first two reports are too old
            item.decide(snapshot(5.0 * k, (9 if k <= 2 else 1, 0)))
        rates, = item.arrivals()
        self.assertEqual(rates.shape, (60, 2))
        self.assertTrue(np.allclose(rates, [12 / 60, 0]))

    def test_forecasts_become_arrivals_per_second(self):
        prediction = mock.Mock(low=np.array([[0, 1, 2, 3.], [0, 0, 0, 0]]), expected=np.array([[3, 6, 6, 12.], [1.5, 3, 4.5, 6]]),
                               high=np.array([[6, 9, 12, 18.], [3, 6, 9, 12]]))
        for kind, count in (("expected", 1), ("range", 3)):
            item = controller(forecast=kind, horizon_s=90)
            item.forecaster = mock.Mock(predict=lambda features: prediction)
            for k in range(1, 13):
                item.decide(snapshot(5.0 * k))
            result = item.arrivals()
            self.assertEqual((len(result), result[0].shape), (count, (90, 2)))
            expected = result[count // 2]
            self.assertTrue(np.allclose(expected[[0, 14, 15, 30, 45, 59], 0], [.2, .2, .2, 0, .4, .4]))
            self.assertTrue(np.allclose(expected[60:], [12 / 60, 6 / 60]))              # beyond the forecast: its average
            if kind == "range":
                self.assertTrue(np.allclose([r[:60].sum(axis=0) for r in result], [[3, 0], [12, 6], [18, 12]]))

    def test_a_waiting_road_gets_green(self):
        item = controller()
        for k in range(1, 8):
            shown = snapshot(5.0 * k, (0, 2), vehicles=(0, 2 * k), spent=5.0 * k)
            commands = validate_commands(item.decide(shown), shown, item.config)
        self.assertEqual([(c.intersection_id, c.remaining_s) for c in commands], [("J1", 0)])


class NeverStops(unittest.TestCase):
    """Decision 0023: a failed decision leaves the signals on their own program, and the run goes on."""

    def test_a_failing_planner_gives_no_command(self):
        item, real = controller(), None
        real = item.planner.decide
        item.planner.decide = mock.Mock(side_effect=RuntimeError("boom"))
        for k in range(1, ERRORS_KEPT + 4):
            self.assertEqual(item.decide(snapshot(5.0 * k, (0, 2), vehicles=(0, 2 * k))), [])
        report = item.report()
        self.assertEqual((report["decisions"], report["fallbacks"], len(report["first_errors"])), (ERRORS_KEPT + 3, ERRORS_KEPT + 3, ERRORS_KEPT))
        self.assertEqual(report["first_errors"][0], {"time_s": 5.0, "error": "RuntimeError: boom"})
        item.planner.decide = real                                       # the next decision tries again
        k = ERRORS_KEPT + 4
        self.assertEqual([c.intersection_id for c in item.decide(snapshot(5.0 * k, (0, 2), vehicles=(0, 2 * k)))], ["J1"])
        self.assertEqual(item.fallbacks, ERRORS_KEPT + 3)

    def test_a_command_outside_the_limits_is_not_given(self):
        item = controller()
        item.planner.decide = lambda time_s, signals, situation: {"J1": 500.0}
        self.assertEqual(item.decide(snapshot(5)), [])
        self.assertIn("outside", item.errors[0]["error"])

    def test_without_the_forecast_model_the_last_minute_is_used(self):
        with mock.patch.object(controller_module, "load_arrival_model", side_effect=OSError("no such file")):
            item = controller()
        self.assertIsNone(item.forecaster)
        self.assertEqual(item.report()["forecast"],
                         {"model_version": None, "instead": "last_minute", "reason": "the forecast model could not be loaded: OSError: no such file"})
        for k in range(1, 15):
            item.decide(snapshot(5.0 * k, (1, 0)))
        self.assertEqual(item.fallbacks, 0)
        self.assertTrue(np.allclose(item.arrivals()[0], [1 / 5, 0]))

    def test_the_report(self):
        self.assertIsNone(create_controller(ControllerConfig("predictive", settings=SETTINGS)).report())     # never started
        item = controller()
        self.assertEqual(item.report()["decision_ms"], None)
        for k in range(1, 4):
            item.decide(snapshot(5.0 * k))
        report = item.report()
        self.assertEqual((report["controller"], report["settings"], report["decisions"], report["fallbacks"], report["first_errors"]),
                         ("predictive", SETTINGS, 3, 0, []))
        self.assertEqual(report["forecast"], {"model_version": "arrivals-2", "instead": None, "reason": None})
        self.assertEqual(set(report["decision_ms"]), {"mean", "p99", "longest"})
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        other = controller(replace(NETWORK, spec=NetworkSpec(id="other", rows=3, columns=4))).report()["forecast"]
        self.assertEqual((other["instead"], other["reason"]), ("last_minute", "model arrivals-2 was not trained on this road network"))


class ScrambledBackend(TraCIBackend):
    """Real SUMO, but every exact lane value is replaced by nonsense."""
    def step(self):
        data = super().step()
        for lane in data["lanes"].values():
            lane.update(vehicle_count=77, queue_length_vehicles=55, mean_speed_mps=1.0, waiting_time_s=9e9,
                        occupancy_percent=0, vehicle_ids=[], queue_extent_m=0.0)
        data["halted_vehicle_ids"], data["junction_vehicles"] = [], {}
        return data


def uneven_arrivals(config):
    """1,300 cars per hour from the west and the east, 25 per hour from every side road."""
    rng, routes, result = random.Random(config.seed), {}, []
    for route in route_choices(config.network):
        routes.setdefault(route[0], []).append(route)
    for road, own in sorted(routes.items()):
        per_second = (1300 if road[0] in "EW" else 25) / 3600
        time_s = rng.expovariate(per_second)
        while time_s < config.duration:
            result.append((time_s, rng.choice(own)))
            time_s += rng.expovariate(per_second)
    return sorted(result)


class SumoCheck(unittest.TestCase):
    def setUp(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")

    def simulate(self, config, backend_type=TraCIBackend):
        """(signal states per second and junction, longest red with a waiting car per road, runner); the runner's
        ``full_roads`` has the green given into full roads."""
        with tempfile.TemporaryDirectory() as directory:
            states, red = [], []
            runner = Runner(config, backend_type(directory), lambda row: None)

            def after_step(runner, data, signals, rows):
                states.append({junction: signal.state for junction, signal in signals.items()})
                red[0].after_step(runner, data, signals, rows)
                runner.full_roads.after_step(runner, data, signals, rows)
            runner.after_step = after_step
            try:
                runner.start()
                red.append(RedWatch(runner.backend.signal_lanes))
                runner.full_roads = FullRoads.from_backend(runner.backend, config.step_length)
                while runner.state == "running":
                    runner.step()
            finally:
                runner.stop()
        self.assertEqual((runner.teleports, runner.collisions, runner.state), (0, 0, "completed"))
        return states, red[0].longest_s, runner

    def assert_safe(self, states, shortest=5, longest=60):
        """Greens inside the limits, full yellow and all-red, always the same order. Returns the greens."""
        lengths = set()
        for junction in states[0]:
            phases = []
            for state in (s[junction] for s in states):
                if phases and phases[-1][0] == state:
                    phases[-1][1] += 1
                else:
                    phases.append([state, 1])
            phases.pop()                                                # cut short by the end of the run
            for k, (state, seconds) in enumerate(phases):
                if "G" in state:
                    self.assertTrue(shortest <= seconds <= longest, (junction, state, seconds))
                    lengths.add(seconds)
                    if k + 2 < len(phases):
                        self.assertEqual(phases[k + 1], [state.replace("G", "y").replace("g", "y"), 3])
                        self.assertEqual(phases[k + 2], ["r" * len(state), 2])
                else:
                    self.assertIn(seconds, (2, 3))
        return lengths

    def test_safe_on_every_scenario(self):
        for name, seed, duration in (("low", 42, 200), ("medium", 42, 200), ("high", 42, 200), ("varied", 1001, 400)):
            with self.subTest(name):
                states, red, runner = self.simulate(load_scenario(name, seed=seed, duration=duration, controller_type="predictive"))
                self.assertGreater(len(self.assert_safe(states)), 5)
                self.assertGreater(runner.commands_applied, duration / 5)
                self.assertLess(max(red.values()), 120)

    def test_safe_on_a_larger_network_without_forecasts(self):
        config = load_scenario("medium", duration=100, controller_type="predictive")
        config = replace(config, network=replace(config.network, id="grid-3x4", rows=3, columns=4))
        states, _, runner = self.simulate(config)
        self.assertEqual(len(states[0]), 12)
        self.assertIsNone(runner.controller.forecaster)
        self.assert_safe(states)

    def test_safe_on_the_grid_with_forecasts(self):
        """Decision 0024: 12 junctions with four greens each, and forecasts from arrivals-2."""
        states, red, runner = self.simulate(load_scenario("grid", seed=2001, duration=300, controller_type="predictive"))
        self.assertEqual(len(states[0]), 12)
        self.assertEqual(runner.controller.forecaster.version, "arrivals-2")
        self.assertEqual(runner.controller.report()["fallbacks"], 0)
        self.assertGreater(runner.commands_applied, 12 * 300 / 5 / 2)
        # Every junction follows its own program: greens within the limits, yellow and all-red untouched.
        greens = set()
        for junction, facts in runner.backend.signal_facts.items():
            program = [(phase["state"], phase["duration_s"]) for phase in facts["phases"]]
            order = [state for state, _ in program]
            phases = []
            for state in (s[junction] for s in states):
                if phases and phases[-1][0] == state:
                    phases[-1][1] += 1
                else:
                    phases.append([state, 1])
            phases.pop()                                                # cut short by the end of the run
            for (state, seconds), (after, _) in zip(phases, phases[1:]):
                places = [k for k, own in enumerate(order) if own == state]      # both all-reds look alike
                self.assertIn(after, {order[(k + 1) % len(order)] for k in places}, junction)
                if is_green_state(state):
                    self.assertTrue(5 <= seconds <= 60, (junction, state, seconds))
                    greens.update(places)
                else:
                    self.assertIn(seconds, {program[k][1] for k in places}, (junction, state))
        self.assertEqual(greens, {0, 2, 5, 7})                          # through and left-turn greens all used

    def test_limits_of_the_scenario_count(self):
        config = load_scenario("medium", duration=300, controller_type="predictive")
        config = replace(config, controller=replace(config.controller, min_green_s=12, max_green_s=33))
        self.assert_safe(self.simulate(config)[0], 12, 33)

    def test_same_run_same_result_and_no_exact_values(self):
        config = load_scenario("medium", duration=200, controller_type="predictive")
        first = self.simulate(config)[0]
        self.assertEqual(first, self.simulate(config)[0])
        self.assertEqual(first, self.simulate(config, ScrambledBackend)[0])

    def test_no_green_into_full_roads(self):
        """Decision 0022, in SUMO: on ``high`` the roads between the junctions fill up."""
        given = {}
        for name in ("fixed_time", "predictive"):
            given[name] = self.simulate(load_scenario("high", seed=1001, duration=400, controller_type=name))[2].full_roads.green_into_full_s
        self.assertGreater(given["fixed_time"], 60)
        self.assertLess(given["predictive"], given["fixed_time"] / 4)        # 19 s against 92 s

    def test_a_run_survives_failed_decisions(self):
        """Decision 0023, in SUMO: from 50 s to 100 s every decision fails, and the signals keep their program."""
        real = Planner.decide

        def failing(planner, time_s, signals, situation):
            if 50 <= time_s < 100:
                raise RuntimeError("planner down")
            return real(planner, time_s, signals, situation)
        with mock.patch.object(Planner, "decide", autospec=True, side_effect=failing):
            states, _, runner = self.simulate(load_scenario("medium", seed=42, duration=200, controller_type="predictive"))
        self.assert_safe(states)
        report = runner.controller.report()
        self.assertEqual((report["fallbacks"], report["first_errors"][0]), (10, {"time_s": 50.0, "error": "RuntimeError: planner down"}))
        self.assertGreater(runner.commands_applied, 15)

    def test_the_command_line_writes_controller_json(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("predictive", "fixed_time"):
                output = Path(directory) / name
                self.assertEqual(simulate_main(["--scenario", "medium", "--duration", "60", "--controller", name, "--output", str(output)]), 0)
                written = (output / "controller.json").exists()
                self.assertEqual(written, name == "predictive")
            report = json.loads((Path(directory) / "predictive" / "controller.json").read_text(encoding="utf-8"))
        self.assertEqual((report["decisions"], report["fallbacks"], report["forecast"]["model_version"]), (11, 0, "arrivals-2"))

    def test_the_red_limit_for_one_busy_and_one_quiet_road(self):
        """Change 6, in SUMO: greens may last 300 s here, so a quiet road could wait that long."""
        longest = {}
        with mock.patch.object(scenario_module, "_constant_arrivals", uneven_arrivals):
            for limit_s in (10_000, 120):
                config = load_scenario("medium", seed=1001, duration=900)
                config = replace(config, controller=ControllerConfig("predictive", max_green_s=300, settings={**SETTINGS, "longest_red_s": limit_s}))
                states, red, _ = self.simulate(config)
                self.assert_safe(states, longest=300)
                longest[limit_s] = max(seconds for road, seconds in red.items() if road[0] in "NS")
        self.assertGreater(longest[10_000], 150)
        self.assertLessEqual(longest[120], 120)
        self.assertGreater(longest[120], 60)


if __name__ == "__main__":
    unittest.main()
