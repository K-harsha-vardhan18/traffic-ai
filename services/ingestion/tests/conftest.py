"""Shared test fixtures; unit tests do not require PostgreSQL."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
SRC = Path(__file__).resolve().parents[1] / "src"
for path in (str(ROOT), str(SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from database.migrate import apply_migrations  # noqa: E402
from traffic_ingestion.repository import register_run  # noqa: E402

FIXTURES = ROOT / "packages" / "contracts" / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def observation_payload() -> dict:
    return copy.deepcopy(load_fixture("TrafficObservation.json"))


@pytest.fixture
def run_payload() -> dict:
    return copy.deepcopy(load_fixture("SimulationRun.json"))


@pytest.fixture
def make_observation(observation_payload):
    def factory(**overrides):
        payload = copy.deepcopy(observation_payload)
        payload.update(overrides)
        return payload

    return factory


@pytest.fixture
def make_run(run_payload):
    def factory(**overrides):
        payload = copy.deepcopy(run_payload)
        payload.update(overrides)
        return payload

    return factory


@pytest.fixture
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; PostgreSQL tests not run")
    return url


@pytest.fixture
def db(database_url):
    """Create an isolated schema, apply migrations, and yield a connection."""
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row

    schema = f"ingestion_test_{uuid4().hex}"
    admin = psycopg.connect(database_url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        dsn = make_conninfo(
            database_url,
            options=f"-c search_path={schema}",
        )
        conn = psycopg.connect(dsn, row_factory=dict_row)
        try:
            apply_migrations(conn)
            yield conn
        finally:
            conn.close()
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


@pytest.fixture
def registered_run(db, run_payload):
    result = register_run(db, run_payload)
    db.commit()
    return result.run
