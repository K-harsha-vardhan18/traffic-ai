"""SimulationUpdate messages and the updates.jsonl replay file (decision 0007)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from traffic_simulation.__main__ import main
from traffic_simulation.backend import binary
from traffic_simulation.controllers import SignalState
from traffic_simulation.live import LiveUpdates, check_update
from traffic_simulation.observations import repository_root

HAS_SCHEMA = importlib.util.find_spec("jsonschema") is not None
RUN = "00000000-0000-4000-8000-000000000001"


def schema_validator():
    from jsonschema import Draft202012Validator, FormatChecker
    schema = json.loads((repository_root() / "packages/contracts/schemas/SimulationUpdate.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker()).validate


class FakeRunner:
    def __init__(self):
        self.state, self.steps, self.time = "running", 3, 3.0
        self.departed, self.arrived, self.completed_wait = 5, 2, 9.0
        self.teleports = self.collisions = 0


ROW = {"lane_id": "W_J1_0", "intersection_id": "J1", "vehicle_count": 3, "queue_length_vehicles": 2,
       "mean_speed_mps": 1.5, "observation_id": "ignored", "simulation_time_s": 3.0}
SIGNALS = {"J1": SignalState("J1", 1, "rrGG", 4.0, 26.0)}


class LiveUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.live = LiveUpdates(RUN, self.sent.append)
        self.runner = FakeRunner()

    def test_after_step_builds_a_snapshot(self):
        update = self.live.after_step(self.runner, {}, SIGNALS, [ROW])
        self.assertEqual(self.sent, [update])
        self.assertEqual((update["sequence"], update["status"], update["step"]), (0, "running", 3))
        self.assertEqual(update["intersections"], [{"intersection_id": "J1", "phase_index": 1, "signal_state": "rrGG",
                                                    "time_in_phase_s": 4.0, "remaining_s": 26.0}])
        self.assertEqual(update["lanes"], [{"lane_id": "W_J1_0", "intersection_id": "J1", "vehicle_count": 3,
                                            "queue_length_vehicles": 2, "mean_speed_mps": 1.5}])
        self.assertEqual(update["totals"]["average_completed_waiting_time_s"], 4.5)
        if HAS_SCHEMA:
            schema_validator()(update)

    def test_status_change_resends_the_snapshot_with_the_next_sequence(self):
        self.assertIsNone(self.live.status_change(self.runner))      # nothing before the first step
        first = self.live.after_step(self.runner, {}, SIGNALS, [ROW])
        self.assertIsNone(self.live.status_change(self.runner))      # status unchanged
        self.runner.state = "paused"
        paused = self.live.status_change(self.runner)
        self.assertEqual((paused["sequence"], paused["status"]), (1, "paused"))
        self.assertEqual((paused["step"], paused["lanes"], paused["intersections"]),
                         (first["step"], first["lanes"], first["intersections"]))

    def test_no_completed_trips_gives_null_wait(self):
        self.runner.arrived = 0
        self.assertIsNone(self.live.after_step(self.runner, {}, SIGNALS, [ROW])["totals"]["average_completed_waiting_time_s"])

    def test_domain_rules(self):
        base = self.live.after_step(self.runner, {}, SIGNALS, [ROW])
        for broken in (
            {**base, "lanes": [{**base["lanes"][0], "queue_length_vehicles": 9}]},
            {**base, "lanes": base["lanes"] * 2},
            {**base, "lanes": [{**base["lanes"][0], "intersection_id": "J9"}]},
            {**base, "totals": {**base["totals"], "completed_vehicles": 99}},
        ):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                check_update(broken)


class ReplayFileTests(unittest.TestCase):
    def test_cli_run_writes_one_valid_update_per_step(self):
        try:
            binary("sumo")
            binary("netconvert")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        if not HAS_SCHEMA or importlib.util.find_spec("traci") is None:
            self.skipTest("Install simulation dependencies")
        validate = schema_validator()
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "run"
            self.assertEqual(main(["--scenario", "low", "--duration", "30", "--output", str(out)]), 0)
            updates = [json.loads(line) for line in (out / "updates.jsonl").read_text(encoding="utf-8").splitlines()]
            observations = [json.loads(line) for line in (out / "observations.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([u["sequence"] for u in updates], list(range(30)))
        self.assertEqual([u["step"] for u in updates], list(range(1, 31)))
        self.assertEqual([u["status"] for u in updates], ["running"] * 29 + ["completed"])
        by_time = {}
        for row in observations:
            by_time.setdefault(row["simulation_time_s"], []).append(
                {k: row[k] for k in ("lane_id", "intersection_id", "vehicle_count", "queue_length_vehicles", "mean_speed_mps")})
        for update in updates:
            validate(update)
            check_update(update)
            self.assertEqual({i["intersection_id"] for i in update["intersections"]}, {"J1", "J2", "J3"})
            # Lane values are exactly that step's observations.
            self.assertEqual(update["lanes"], by_time[update["simulation_time_s"]])


if __name__ == "__main__":
    unittest.main()
