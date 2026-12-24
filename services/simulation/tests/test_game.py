"""One round of "Beat the AI" (plan step 25a, decision 0027). Checks 1-5 of the decision."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from traffic_simulation import game as game_module
from traffic_simulation.controllers import ControllerConfig, SignalState, Snapshot, create_controller
from traffic_simulation.game import ROUND_S, ROUNDS, WARM_UP_S, AfterWarmUp, Game, GameBackend, Player, PressRefused, round_config
from traffic_simulation.scenario import available_scenarios
from traffic_simulation.seeds import HeldOutSeedError, require_development, split_of


def sumo_available():
    from traffic_simulation.backend import binary
    try:
        binary("sumo")
        binary("netconvert")
    except FileNotFoundError:
        return False
    return importlib.util.find_spec("traci") is not None


class Rounds(unittest.TestCase):
    def test_a_round_number_is_a_seed_that_nothing_else_may_use(self):
        self.assertEqual({split_of(round_config(n).seed) for n in (1, 500, 999)}, {"game"})
        self.assertEqual((round_config(1).seed, round_config(999).seed, len(ROUNDS)), (5001, 5999, 999))
        for wrong in (0, 1000, 9001, -1, 1.0, True, "1", None):
            with self.assertRaises(ValueError):
                round_config(wrong)
        with self.assertRaises(HeldOutSeedError):
            require_development([5001])

    def test_the_game_is_not_a_scenario_for_runs(self):
        self.assertNotIn("game", available_scenarios())
        self.assertEqual((round_config(1).network.junction_count, round_config(1).duration), (1, WARM_UP_S + ROUND_S))


class PlayerButton(unittest.TestCase):
    """The player's controller on its own: a green of 60 s unless it is ended."""
    def decide(self, player, state="GGrr", spent=20.0, remaining=40.0):
        signal = SignalState("J1", 0, state, spent, remaining)
        return [(c.intersection_id, c.remaining_s) for c in player.decide(Snapshot(100.0, {"J1": signal}, {}))]

    def setUp(self):
        self.player = Player(ControllerConfig(interval_s=1))

    def test_without_a_press_a_green_lasts_as_long_as_allowed(self):
        self.assertEqual(self.decide(self.player, spent=1.0, remaining=29.0), [("J1", 59.0)])
        self.assertEqual(self.decide(self.player), [])                  # already set
        self.assertEqual(self.decide(self.player, state="yyrr", spent=1, remaining=2), [])

    def test_an_early_press_waits_for_the_shortest_green(self):
        self.player.pressed = True
        self.assertEqual(self.decide(self.player, spent=3.0, remaining=57.0), [])
        self.assertEqual(self.decide(self.player, spent=5.0, remaining=55.0), [("J1", 0.0)])

    def test_a_press_ends_one_green_only(self):
        self.player.pressed = True
        self.assertEqual(self.decide(self.player), [("J1", 0.0)])
        self.decide(self.player, state="yyrr", spent=1, remaining=2)
        self.assertEqual(self.decide(self.player, state="rrGG", spent=30, remaining=30), [])


@unittest.skipUnless(sumo_available(), "SUMO is not installed")
class RoundInSumo(unittest.TestCase):
    def play(self, number, press=lambda second: False, backend=GameBackend):
        """All frames of both sides, the result and the game."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            game = Game(number, Path(directory), backend)
            try:
                frames = [game.start()]
                while not game.over:
                    if press(game.time_s):
                        try:
                            game.end_green()
                        except PressRefused:
                            pass
                    frames.append(game.step())
                trips = {side: ET.parse(Path(directory) / side / "tripinfo.xml").getroot().findall("tripinfo")
                         for side in ("player", "ai")} if backend is not GameBackend else None
                return frames, game.result(), game, trips
            finally:
                game.close()

    @staticmethod
    def greens(frames, side="player"):
        """(road pair, how long) of every green that began and ended in the round."""
        found, now = [], None
        for frame in frames:
            own = frame[side]
            colour = next((road for road in ("north", "east") if own["signals"][road] == "green"), None)
            if now and colour != now[0]:
                found.append(now)
            now = (colour, own["green_s"]) if colour else None
        return found

    def test_same_cars_and_live_delay_equals_sumos_own(self):
        # Nobody presses: greens of 60 s, so many cars cannot even enter at the end.
        frames, result, game, trips = self.play(346, backend=lambda path: GameBackend(path, tripinfo_output=True, unfinished_trips=True))
        self.assertEqual([frame["player"]["time_s"] for frame in frames], list(range(ROUND_S + 1)))
        self.assertEqual(frames[0]["player"]["cars"], frames[0]["ai"]["cars"])
        self.assertEqual(result["player"]["cars"], result["ai"]["cars"])
        self.assertEqual({t.get("id") for t in trips["player"]}, {t.get("id") for t in trips["ai"]})
        self.assertGreater(frames[-1]["player"]["waiting_to_enter"], 0)
        for side, own in trips.items():
            exact = sum(float(t.get("timeLoss")) + float(t.get("departDelay")) for t in own)
            live = game._last[side]["game"]["delay_s"]
            self.assertAlmostEqual(live / exact, 1, delta=0.01, msg=side)
            self.assertEqual(len(own), result[side]["cars"])
        for side in ("player", "ai"):
            self.assertEqual(result[side]["total_delay_s"], round(frames[-1]["player"]["delay_s"][side]))
        self.assertEqual({length for _, length in self.greens(frames)[1:]}, {60.0})
        self.assertGreater(result["player"]["total_delay_s"], result["ai"]["total_delay_s"])
        self.assertEqual(result["winner"], "ai")
        self.assertEqual((game.forecast_model, game.ai.fallbacks), ("arrivals-2", 0))

        from traffic_simulation.observations import contract_validator
        check = contract_validator("GameUpdate", lambda update: None)
        for sequence, frame in enumerate(frames):
            for own in frame.values():
                check({"schema_version": "1.0.0", "game_id": "5f0c1a3e-6c1b-4b7e-9a53-0d6c2f1e8b11", "sequence": sequence, "status": "running", **own})
        check = contract_validator("GameRound", lambda document: None)
        check({"schema_version": "1.0.0", "game_id": "5f0c1a3e-6c1b-4b7e-9a53-0d6c2f1e8b11", "round_number": 346, "speed": 1, "duration_s": ROUND_S,
               "status": "completed", "forecast_model": game.forecast_model, "result": result})

    def test_presses_keep_the_limits_and_never_touch_the_ai(self):
        idle, _, _, _ = self.play(3)
        hammering, _, game, _ = self.play(3, press=lambda second: True)
        greens = self.greens(hammering)
        self.assertGreater(len(greens), 10)
        self.assertEqual({length for _, length in greens[1:]}, {5.0})       # as short as allowed, never shorter
        self.assertEqual([f["ai"]["cars"] for f in idle], [f["ai"]["cars"] for f in hammering])
        with self.assertRaises(PressRefused):                               # after the end
            game.end_green()

    def test_a_press_takes_effect_in_the_next_second_and_yellow_refuses(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            game = Game(3, Path(directory))
            try:
                with self.assertRaises(PressRefused):                       # before the start
                    game.end_green()
                game.start()
                before = game.frames()["player"]
                while not (before["green_s"] or 0) >= 10:
                    before = game.step()["player"]
                road = next(road for road, colour in before["signals"].items() if colour == "green")
                game.end_green()
                game.end_green()                                            # twice is once
                self.assertEqual(game.step()["player"]["signals"][road], "yellow")
                with self.assertRaises(PressRefused):
                    game.end_green()
                after = [game.step()["player"] for _ in range(20)]
                self.assertEqual(after[-1]["signals"][road], "red")
                self.assertIsNotNone(after[-1]["green_s"])                  # the other road, still green
            finally:
                game.close()

    def test_the_ai_plays_as_predictive_does_on_its_own(self):
        from dataclasses import replace
        from traffic_simulation.backend import TraCIBackend
        from traffic_simulation.runner import Runner

        frames, _, _, _ = self.play(7)
        config = round_config(7)
        config = replace(config, controller=replace(config.controller, type="predictive"))
        for allowed in (True, False):
            ai = create_controller(config.controller)
            if allowed:
                ai.forecast_also_on = config.network
            states = []
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                runner = Runner(config, TraCIBackend(directory), lambda row: None, controller=AfterWarmUp(ai))
                try:
                    runner.start()
                    while runner.state == "running":
                        data = runner.step()
                        if runner.time >= WARM_UP_S:
                            states.append(data["signals"]["J1"]["spent"] if "G" in data["signals"]["J1"]["state"] else None)
                finally:
                    runner.stop()
            # Without the game's permission the rule of decision 0021 holds: no model on an unknown network.
            self.assertEqual(ai.report()["forecast"]["model_version"], "arrivals-2" if allowed else None)
            if allowed:
                self.assertEqual(states, [frame["ai"]["green_s"] for frame in frames])


if __name__ == "__main__":
    unittest.main()
