# Database migrations

Owner: Data. Numbered SQL migrations live here. The lightweight runner is
`database/migrate.py`; it records applied files in `schema_migrations` and
applies each migration in its own transaction. Concurrent migration runners are
not expected, so no advisory lock is used.

## Apply

From the repository root, with `DATABASE_URL` set:

```powershell
.\.venv\Scripts\python.exe -m database.migrate
```

Or pass an explicit URL:

```powershell
.\.venv\Scripts\python.exe -m database.migrate `
    --database-url "postgresql://traffic:traffic_local_only@127.0.0.1:5432/traffic"
```

The runner is idempotent: already recorded migrations are skipped.

## Schema

`0001_ingestion_schema.sql` creates:

- `simulation_runs` — canonical `SimulationRun` v1.0.0 fields plus internal
  `created_at`/`updated_at` audit columns.
- `traffic_observations` — canonical `TrafficObservation` v1.0.0 fields plus
  `ingested_at`, foreign key, duplicate-prevention constraints, and query
  indexes.
- `simulation_run_metadata` — non-contract sidecar for Module 1 metadata and
  summary artifacts.

`schema_migrations` is created by the runner, not by a numbered migration.

## PostgreSQL for integration tests

The ingestion integration tests use `TEST_DATABASE_URL` and create a unique
schema. The database user must be allowed to create and drop schemas.

Docker Compose alternative from the repository root:

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infrastructure/compose.yaml up -d postgres
$env:TEST_DATABASE_URL = "postgresql://traffic:traffic_local_only@127.0.0.1:5432/traffic"
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q
```

If Docker or PostgreSQL is unavailable, leave `TEST_DATABASE_URL` unset; those
tests are reported as skipped, not passed.
