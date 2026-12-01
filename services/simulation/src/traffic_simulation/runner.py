"""Single-threaded orchestration; pause/resume are explicit API operations."""
from uuid import uuid4
from .observations import observation


class Runner:
    def __init__(self, config, backend, validate, emit=lambda row: None, diagnostics=lambda row: None, run_id=None):
        self.config, self.backend, self.validate = config, backend, validate
        self.emit, self.diagnostics = emit, diagnostics
        self.run_id = str(run_id or uuid4())
        self.state = "created"
        self.time = 0.0
        self.steps = self.departed = self.arrived = self.samples = self.queue_sum = self.queue_max = 0
        self.teleports = self.collisions = 0
        self.wait = {}
        self.completed_wait = 0.0
        self.error = None

    def start(self):
        if self.state != "created":
            raise RuntimeError("start requires created state")
        try:
            self.backend.start(self.config)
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
            self.diagnostics({"run_id": self.run_id, **data})
            if self.steps >= round(self.config.duration / self.config.step_length):
                self.backend.close()
                self.state = "completed"
            return data
        except BaseException as exc:
            self._fail(exc)
            raise

    def summary(self):
        return {"run_id": self.run_id, "status": self.state, "simulated_duration_s": self.time,
                "departed_vehicles": self.departed, "completed_vehicles": self.arrived,
                "average_completed_waiting_time_s": self.completed_wait / self.arrived if self.arrived else None,
                "mean_queue_vehicles_per_lane_sample": self.queue_sum / self.samples if self.samples else None,
                "max_queue_vehicles_per_lane": self.queue_max, "observation_count": self.samples,
                "teleports_started": self.teleports, "colliding_vehicles": self.collisions,
                "time_to_teleport_s": self.config.time_to_teleport, "error": self.error}
