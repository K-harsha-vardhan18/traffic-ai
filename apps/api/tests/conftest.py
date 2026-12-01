"""API test fixtures. Run-endpoint tests need TEST_DATABASE_URL (skipped without it)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
for path in (str(ROOT), str(HERE)):          # database.migrate, api_helpers
    if path not in sys.path:
        sys.path.insert(0, path)


@pytest.fixture
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; PostgreSQL tests not run")
    return url


@pytest.fixture
def schema_dsn(database_url):
    """A fresh schema with all migrations applied; yields a DSN that uses it."""
    import psycopg
    from psycopg.conninfo import make_conninfo
    from database.migrate import apply_migrations

    schema = f"api_test_{uuid4().hex}"
    admin = psycopg.connect(database_url, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{schema}"')
    dsn = make_conninfo(database_url, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(dsn) as conn:
            apply_migrations(conn)
        yield dsn
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


@pytest.fixture
def query(schema_dsn):
    import psycopg

    def run(sql, *params):
        with psycopg.connect(schema_dsn) as conn:
            return conn.execute(sql, params).fetchall()
    return run
