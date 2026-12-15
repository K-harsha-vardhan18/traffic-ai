"""Helpers for the API tests (unique module name, so it never clashes with other test folders)."""
from __future__ import annotations

import json
import time
from uuid import uuid4

from traffic_simulation.sensors import Detector


class FakeBackend:
    """Stands in for TraCIBackend: one lane, valid observations, no SUMO."""

    lanes = {"W_J1_0": "J1"}
    lane_upstream = {"W_J1_0": "W"}
    lane_lengths = {"W_J1_0": 100.0}
    jam_spacing_m = 7.5
    detectors = [Detector("W_J1_0", "J1", "stop", 95.0), Detector("W_J1_0", "J1", "advance", 10.0)]
    signal_lanes = {"J1": ["W_J1_0"] * 4}
    metadata = {"sumo_version": [0, "fake"], "command": ["fake"],
                "lanes": {"W_J1_0": {"intersection_id": "J1", "length_m": 100.0, "fed_by": []}}}

    def __init__(self, directory):
        self.directory = directory
        self.time = 0.0
        self.closed = 0

    def start(self, config):
        self.config = config

    def close(self):
        self.closed += 1

    def apply(self, commands):
        pass

    def step(self):
        self.time += self.config.step_length
        # The queue cycles 0..2 so consecutive live updates differ.
        queue = int(self.time) % 3
        return {"time": self.time, "departed": [], "arrived": [],
                "signals": {"J1": {"phase": int(self.time // 30) % 2, "state": "GgrR" if int(self.time // 30) % 2 == 0 else "rRGg",
                                   "spent": self.time % 30, "next_switch": self.time + 30 - self.time % 30}},
                "teleport_started_ids": [], "colliding_vehicle_ids": [], "halted_vehicle_ids": ["v1", "v2"][:queue],
                "detectors": {i: {"passed_speeds_mps": [], "occupancy_percent": 0.0} for i in ("W_J1_0:stop", "W_J1_0:advance")},
                "lanes": {"W_J1_0": {"vehicle_count": 2, "queue_length_vehicles": queue, "mean_speed_mps": 3,
                                      "waiting_time_s": 1, "occupancy_percent": 5, "vehicle_ids": ["v1", "v2"],
                                      "queue_extent_m": 7.5 * queue, "length_m": 100.0}}}


def next_message(websocket):
    """The next JSON message, or ("closed", code) once the server has closed the socket."""
    message = websocket.receive()
    if message["type"] == "websocket.close":
        return ("closed", message.get("code"))
    return json.loads(message["text"])


def validate_update(update):
    from traffic_ingestion.contracts import validate_contract
    from traffic_simulation.live import check_update
    validate_contract("SimulationUpdate.schema.json", update)
    check_update(update)


def new_run(scenario_id="low", duration_s=600, seed=42, step_length_s=1, controller_type="fixed_time", **overrides):
    return {"schema_version": "1.2.0", "run_id": str(uuid4()), "scenario_id": scenario_id,
            "controller_type": controller_type, "seed": seed,
            "duration_s": duration_s, "step_length_s": step_length_s, "status": "created", **overrides}


def command(run_id, action, command_id=None):
    return {"schema_version": "1.1.0", "run_id": run_id, "command_id": command_id or str(uuid4()),
            "action": action}


def wait_for(predicate, timeout=30.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError("condition not met within %.0f s" % timeout)
        time.sleep(interval)
