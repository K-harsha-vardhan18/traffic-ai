"""Single-threaded orchestration; pause/resume are explicit API operations."""
from dataclasses import asdict
from uuid import uuid4

from .controllers import NetworkInfo, SignalState, Snapshot, create_controller, validate_commands
from .observations import observation
from .scenario import average_lane_vph
from .seeds import HeldOutSeedError, split_of
from .sensors import SensorSystem


class Runner:
    def __init__(self, config, backend, validate, emit=lambda row: None, diagnostics=lambda row: None,
                 run_id=None, controller=None, after_step=lambda runner, data, signals, rows: None,
                 emit_detector=lambda row: None, emit_signal=lambda row: None, final_test=False):
        self.config, self.backend, self.validate = config, backend, validate
        self.emit, self.diagnostics = emit, diagnostics
        # DetectorObservation rows, one per sensor and interval (decision 0014).
        self.emit_detector = emit_detector
        # SignalObservation rows, one per lane and interval (decision 0016).
        self.emit_signal = emit_signal
        self.sensors = None
        # Called once per step, after the state is final for that step (live updates, decision 0007).
        self.after_step = after_step
        self.controller = controller or create_controller(config.controller)
        # ``final_test`` is for the final comparison only (plan step 28).
        if split_of(config.seed) == "test" and not self.controller.may_run_test_seeds and not final_test:
            raise HeldOutSeedError(f"seed {config.seed} is a test seed: {self.controller.name} may not run it before the final comparison")
        self.run_id = str(run_id or uuid4())
        self.state = "created"
        self.time = 0.0
        self._signals = {}              # after the latest step
        self.steps = self.departed = self.arrived = self.samples = self.queue_sum = self.queue_max = 0
        self.teleports = self.collisions = 0
        self.commands_applied = 0
        self.wait = {}
        self.completed_wait = 0.0
        self.error = None
        self.total_steps = round(config.duration / config.step_length)
        self.interval_steps = round(config.controller.interval_s / config.step_length)

    def start(self):
        if self.state != "created":
            raise RuntimeError("start requires created state")
        try:
            self.backend.start(self.config)
            self.sensors = SensorSystem(self.run_id, self.backend.detectors, self.backend.signal_lanes,
                                        self.config.step_length, self.emit_detector, self.emit_signal)
            self.controller.reset(NetworkInfo(dict(self.backend.lanes), dict(getattr(self.backend, "phases", {})),
                                              dict(self.backend.lane_lengths), tuple(self.backend.detectors),
                                              getattr(self.backend, "signal_facts", {}), average_lane_vph(self.config),
                                              getattr(self.backend, "lane_facts", {}), self.config.network))
            self.state = "running"
        except BaseException as exc:
            self._fail(exc)
            raise

    def pause(self):
        if self.state != "running":
            raise RuntimeError("pause requires running state")
        self.state = "paused"

    def resume(self):
        if self.state != "paused":
            raise RuntimeError("resume requires paused state")
        self.state = "running"

    def stop(self):
        if self.state in {"completed", "failed", "cancelled"}:
            return
        self.state = "cancelled"
        self.backend.close()

    def _fail(self, exc):
        self.error = str(exc)
        self.state = "failed"
        try:
            self.backend.close()
        except Exception as cleanup:
            self.error += f"; cleanup: {cleanup}"

    def _signal_states(self, signals):
        # Time in phase comes from SUMO (getSpentDuration), not local bookkeeping.
        return {junction: SignalState(junction, s["phase"], s["state"], s["spent"], s["next_switch"] - self.time)
                for junction, s in signals.items()}

    def _decide(self, signal_states):
        # Sensor data only: exact lane values never reach a controller (decision 0014).
        snapshot = Snapshot(self.time, signal_states, dict(self.backend.lanes),
                            self.sensors.time_s, self.sensors.reports, self.sensors.queues, self.sensors.signals)
        commands = validate_commands(self.controller.decide(snapshot), snapshot, self.config.controller)
        if commands:
            self.backend.apply(commands)
            self.commands_applied += len(commands)
        return commands

    def decide_now(self):
        """Ask the controller once more before the next step, with the same checks: a player may press the
        button between two steps (decision 0027)."""
        if self.state != "running":
            raise RuntimeError("decide_now requires running state")
        return self._decide(self._signals)

    def step(self):
        if self.state == "paused":
            return None
        if self.state != "running":
            raise RuntimeError("step requires running state")
        try:
            data = self.backend.step()
            interval = data["time"] - self.time
            if interval <= 0:
                raise ValueError("simulation clock did not advance")
            self.time = data["time"]
            self.steps += 1
            self.departed += len(data["departed"])
            self.teleports += len(data["teleport_started_ids"])
            # SUMO lists each vehicle involved, so a two-car collision counts 2.
            self.collisions += len(data["colliding_vehicle_ids"])
            for vehicle in data["halted_vehicle_ids"]:
                self.wait[vehicle] = self.wait.get(vehicle, 0.0) + interval
            for vehicle in data["arrived"]:
                self.arrived += 1
                self.completed_wait += self.wait.pop(vehicle, 0.0)
            signal_states = self._signals = self._signal_states(data["signals"])
            rows = []
            for lane, values in sorted(data["lanes"].items()):
                row = observation(self.run_id, self.steps, self.time, interval, lane, self.backend.lanes[lane], values)
                self.validate(row)
                rows.append(row)
            for row in rows:
                self.emit(row)
                q = row["queue_length_vehicles"]
                self.samples += 1
                self.queue_sum += q
                self.queue_max = max(self.queue_max, q)
            self.sensors.add_step(self.time, data["detectors"], {j: s["state"] for j, s in data["signals"].items()})
            final = self.steps >= self.total_steps
            commands = []
            if not final and self.steps % self.interval_steps == 0:
                commands = self._decide(signal_states)
            # Sensor readings have their own file (detectors.jsonl).
            self.diagnostics({"run_id": self.run_id, **{k: v for k, v in data.items() if k != "detectors"},
                              "controller_commands": [asdict(c) for c in commands]})
            if final:
                self.backend.close()
                self.state = "completed"
            self.after_step(self, data, signal_states, rows)
            return data
        except BaseException as exc:
            self._fail(exc)
            raise

    def summary(self):
        return {"run_id": self.run_id, "status": self.state, "scenario_id": self.config.scenario_id,
                "controller": self.controller.name or self.config.controller.type, "simulated_duration_s": self.time,
                "departed_vehicles": self.departed, "completed_vehicles": self.arrived,
                "average_completed_waiting_time_s": self.completed_wait / self.arrived if self.arrived else None,
                "mean_queue_vehicles_per_lane_sample": self.queue_sum / self.samples if self.samples else None,
                "max_queue_vehicles_per_lane": self.queue_max, "observation_count": self.samples,
                "teleports_started": self.teleports, "colliding_vehicles": self.collisions,
                "time_to_teleport_s": self.config.time_to_teleport,
                "controller_commands_applied": self.commands_applied, "error": self.error}
