"""API settings, read from the environment once at startup."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    # Without a database the health endpoint still works; run endpoints return 503.
    database_url: str | None = None
    # Each API-controlled run writes metadata.json, observations.jsonl and
    # summary.json to <runs_dir>/<run_id>/ (the same protocol as the CLI).
    runs_dir: Path = Path("artifacts/api-runs")
    # Simulated seconds per wall-clock second; 0 runs as fast as possible.
    # Pacing only adds wall-clock waits between steps, so results do not change.
    sim_speed: float = 10.0
    # SUMO runs are heavy; starting more than this many at once is a 409.
    max_active_runs: int = 1
    # KPI window for API runs (decision 0010): a chart point every simulated minute.
    kpi_window_s: float = 60.0

    def __post_init__(self):
        if not math.isfinite(self.sim_speed) or not (self.sim_speed == 0 or self.sim_speed >= 0.1):
            raise ValueError("TRAFFIC_SIM_SPEED must be 0 (unpaced) or at least 0.1")
        if self.max_active_runs < 1:
            raise ValueError("TRAFFIC_MAX_ACTIVE_RUNS must be at least 1")
        if not math.isfinite(self.kpi_window_s) or self.kpi_window_s <= 0:
            raise ValueError("TRAFFIC_KPI_WINDOW_S must be a positive number of seconds")

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        defaults = cls()
        return cls(
            database_url=env.get("DATABASE_URL") or None,
            runs_dir=Path(env.get("TRAFFIC_RUNS_DIR") or defaults.runs_dir),
            sim_speed=float(env.get("TRAFFIC_SIM_SPEED") or defaults.sim_speed),
            max_active_runs=int(env.get("TRAFFIC_MAX_ACTIVE_RUNS") or defaults.max_active_runs),
            kpi_window_s=float(env.get("TRAFFIC_KPI_WINDOW_S") or defaults.kpi_window_s),
        )
