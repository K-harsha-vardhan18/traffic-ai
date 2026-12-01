"""Helpers for the API tests (unique module name, so it never clashes with other test folders)."""
from __future__ import annotations

import time
from uuid import uuid4


class FakeBackend:
    """Stands in for TraCIBackend: one lane, valid observations, no SUMO."""

    lanes = {"W_J1_0": "J1"}
    metadata = {"sumo_version": [0, "fake"], "command": ["fake"]}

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
        return {"time": self.time, "departed": [], "arrived": [], "signals": {},
                "teleport_started_ids": [], "colliding_vehicle_ids": [], "halted_vehicle_ids": [],
                "lanes": {"W_J1_0": {"vehicle_count": 2, "queue_length_vehicles": 1, "mean_speed_mps": 3,
                                      "waiting_time_s": 1, "occupancy_percent": 5}}}


def new_run(scenario_id="low", duration_s=600, seed=42, step_length_s=1, **overrides):
    return {"schema_version": "1.1.0", "run_id": str(uuid4()), "scenario_id": scenario_id, "seed": seed,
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
