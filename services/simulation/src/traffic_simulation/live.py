"""SimulationUpdate messages (contract 1.0.0, decision 0007), built in memory.

The same messages go to live WebSocket clients and, one per line, to the run's
``updates.jsonl`` replay file. They are built from what the runner already holds
after a step, so the control loop never reads the database.

    live = LiveUpdates(run_id, publish)
    runner = Runner(..., after_step=live.after_step)
    ...
    live.status_change(runner)    # after pause / resume / stop / failure
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

SCHEMA_VERSION = "1.0.0"
TERMINAL = frozenset({"completed", "failed", "cancelled"})


def check_update(update: dict[str, Any]) -> None:
    """Domain rules JSON Schema cannot express; raises ValueError."""
    signals = [i["intersection_id"] for i in update["intersections"]]
    lanes = [lane["lane_id"] for lane in update["lanes"]]
    if len(set(signals)) != len(signals) or len(set(lanes)) != len(lanes):
        raise ValueError("duplicate intersection or lane id in update")
    for lane in update["lanes"]:
        if lane["queue_length_vehicles"] > lane["vehicle_count"]:
            raise ValueError(f"{lane['lane_id']}: queue exceeds vehicle count")
        if signals and lane["intersection_id"] not in signals:
            raise ValueError(f"{lane['lane_id']}: intersection {lane['intersection_id']} not in update")
    totals = update["totals"]
    if totals["completed_vehicles"] > totals["departed_vehicles"]:
        raise ValueError("completed vehicles exceed departed vehicles")


class LiveUpdates:
    """Numbers messages per run and remembers the latest snapshot for status changes."""

    def __init__(self, run_id: str, publish: Callable[[dict[str, Any]], None]):
        self.run_id = run_id
        self.publish = publish
        self.sequence = 0
        self.latest: dict[str, Any] | None = None

    def _send(self, update: dict[str, Any]) -> dict[str, Any]:
        check_update(update)
        self.latest = update
        self.sequence += 1
        self.publish(update)
        return update

    def after_step(self, runner, data, signal_states: dict, rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """Runner.after_step hook: one update per completed step."""
        intersections = [
            {"intersection_id": s.intersection_id, "phase_index": int(s.phase_index), "signal_state": s.state,
             "time_in_phase_s": max(0.0, float(s.time_in_phase_s)), "remaining_s": max(0.0, float(s.remaining_s))}
            for _, s in sorted(signal_states.items())
        ]
        lanes = [
            {"lane_id": row["lane_id"], "intersection_id": row["intersection_id"], "vehicle_count": row["vehicle_count"],
             "queue_length_vehicles": row["queue_length_vehicles"], "mean_speed_mps": row["mean_speed_mps"]}
            for row in rows
        ]
        return self._send({
            "schema_version": SCHEMA_VERSION, "run_id": self.run_id, "sequence": self.sequence,
            "status": runner.state, "step": runner.steps, "simulation_time_s": float(runner.time),
            "intersections": intersections, "lanes": lanes, "totals": self._totals(runner),
        })

    def status_change(self, runner) -> dict[str, Any] | None:
        """Re-send the latest snapshot with the runner's new status (pause, resume, stop, failure).

        Nothing is sent before the first step (there is no snapshot yet) or when
        the status has not changed.
        """
        if self.latest is None or self.latest["status"] == runner.state:
            return None
        return self._send({**self.latest, "sequence": self.sequence, "status": runner.state,
                           "totals": self._totals(runner)})

    @staticmethod
    def _totals(runner) -> dict[str, Any]:
        return {
            "departed_vehicles": runner.departed, "completed_vehicles": runner.arrived,
            "average_completed_waiting_time_s": runner.completed_wait / runner.arrived if runner.arrived else None,
            "teleports_started": runner.teleports, "colliding_vehicles": runner.collisions,
        }
