"""Cross-module integration: a real SUMO run is ingested into PostgreSQL while it runs.

Requires SUMO (sumo + netconvert on PATH or SUMO_HOME), the simulation and
ingestion packages, and TEST_DATABASE_URL. Skipped otherwise; never faked.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _sumo_available() -> bool:
    home = os.environ.get("SUMO_HOME")
    found = lambda name: shutil.which(name) or (home and any((Path(home) / "bin").glob(name + "*")))
    return bool(found("sumo") and found("netconvert"))


pytestmark = [
    pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"),
    pytest.mark.skipif(importlib.util.find_spec("traffic_simulation") is None
                       or importlib.util.find_spec("traffic_ingestion") is None,
                       reason="install services/simulation and services/ingestion"),
    pytest.mark.skipif(not _sumo_available(), reason="SUMO is not installed"),
]


@pytest.fixture
def db():
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row
    from database.migrate import apply_migrations

    url = os.environ["TEST_DATABASE_URL"]
    schema = f"live_test_{uuid4().hex}"
    admin = psycopg.connect(url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        conn = psycopg.connect(make_conninfo(url, options=f"-c search_path={schema}"), row_factory=dict_row)
        try:
            apply_migrations(conn)
            conn.commit()
            yield conn
        finally:
            conn.close()
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_sumo_observations_reach_postgres_during_the_run(db, tmp_path):
    from traffic_ingestion.follow import follow_run
    from traffic_ingestion.repository import get_run, run_statistics

    run_dir = tmp_path / "medium-run"
    simulation = subprocess.Popen(
        [sys.executable, "-m", "traffic_simulation", "--scenario", "medium", "--output", str(run_dir)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    seen_while_running = []

    def on_batch(progress):
        # Count rows in PostgreSQL through a query, not the follower's own tally.
        with db.cursor() as cursor:
            cursor.execute("SELECT count(*) AS n FROM traffic_observations")
            stored = cursor.fetchone()["n"]
        if simulation.poll() is None and not (run_dir / "summary.json").exists():
            seen_while_running.append((progress.latest_simulation_time_s, stored))

    try:
        progress = follow_run(db, run_dir, poll_interval_s=0.05, start_timeout_s=60, idle_timeout_s=60,
                              on_batch=on_batch)
    finally:
        out, err = simulation.communicate(timeout=120)
    assert simulation.returncode == 0, err

    # Rows were queryable in PostgreSQL while SUMO was still running.
    assert seen_while_running, "no batch was committed while the simulation was running"
    time_s, stored = seen_while_running[0]
    assert stored > 0 and time_s < 600

    assert progress.status == "completed"
    assert progress.inserted == 12 * 600
    assert get_run(db, progress.run_id)["status"] == "completed"
    stats = run_statistics(db, progress.run_id)
    assert (stats["observation_count"], stats["lane_count"], stats["intersection_count"]) == (7200, 12, 3)
    assert stats["max_queue_vehicles"] == 31          # same as the recorded medium/seed-42 run
