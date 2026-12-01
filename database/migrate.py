"""Apply the numbered SQL migrations in database/migrations.

The runner is intentionally small: it records applied filenames in
schema_migrations and applies each remaining file in its own transaction.
Concurrent migration runners are not expected for this project, so no advisory
lock is used.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

import psycopg

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

SCHEMA_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


def migration_files(migrations_dir: Path = DEFAULT_MIGRATIONS_DIR) -> list[Path]:
    directory = Path(migrations_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"Migration directory not found: {directory}")
    return sorted(path for path in directory.glob("*.sql") if path.is_file())


def apply_migrations(
    conn: psycopg.Connection,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """Apply unapplied migrations and return their versions in order."""
    with conn.cursor() as cursor:
        cursor.execute(SCHEMA_MIGRATIONS_SQL)
    conn.commit()

    applied: list[str] = []
    for path in migration_files(migrations_dir):
        version = path.stem
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM schema_migrations WHERE version = %s",
                (version,),
            )
            already_applied = cursor.fetchone() is not None
        if already_applied:
            continue

        with conn.transaction():
            with conn.cursor() as cursor:
                cursor.execute(path.read_text(encoding="utf-8"))
                cursor.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (version,),
                )
        applied.append(version)
    return applied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply PostgreSQL migrations")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="PostgreSQL URL; defaults to DATABASE_URL",
    )
    parser.add_argument(
        "--migrations",
        type=Path,
        default=DEFAULT_MIGRATIONS_DIR,
        help="Directory containing numbered *.sql migrations",
    )
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("--database-url or DATABASE_URL is required")

    try:
        with psycopg.connect(args.database_url) as conn:
            applied = apply_migrations(conn, args.migrations)
    except (psycopg.Error, OSError) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1

    if applied:
        print("Applied: " + ", ".join(applied))
    else:
        print("No pending migrations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
