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

`0002_network_forecast_decision_tables.sql` creates:

- `intersections` and `lanes` — network topology keyed by `network_id`, so
  generated networks of different sizes can coexist. Lanes reference their
  intersection within the same network.
- `traffic_forecasts` — canonical `TrafficForecast` fields (2.0.0 since 0005) plus
  `created_at`; one row per run/lane/issue time/horizon/model version.
- `signal_decisions` — canonical `SignalDecision` v1.0.0 fields plus
  `created_at`; one row per run/intersection/effective time/policy version.

No code writes to the 0002 tables yet; forecasting, optimization and the network
generator will populate them in later plan steps.

`0003_run_paused_status.sql` (decision 0005, `SimulationRun` 1.1.0):

- `simulation_runs.status` also allows `paused`; `schema_version` allows `1.0.0` and `1.1.0`.
- A row labelled `1.0.0` can never be `paused`. Existing rows keep `1.0.0` until their
  status next changes; every status update writes the current version.

`0004_run_controller_type.sql` (decision 0008, `SimulationRun` 1.2.0):

- `simulation_runs.controller_type` (required). Existing rows get `fixed_time`, which is exact:
  it was the only registered controller before 1.2.0. New rows must say which controller they use.
- `schema_version` allows `1.0.0`, `1.1.0` and `1.2.0`; `paused` is allowed from 1.1.0 on.

`0005_arrival_forecasts.sql` (decision 0017, `TrafficForecast` 2.0.0):

- `traffic_forecasts` gets `expected_vehicles`, `low_vehicles`, `high_vehicles` and `range_percent`
  instead of `predicted_queue_length_vehicles`, and checks that low <= expected <= high.
- The table was never written to. If it has rows, the migration fails and changes nothing.

`schema_migrations` is created by the runner, not by a numbered migration.

## PostgreSQL for integration tests

The ingestion integration tests use `TEST_DATABASE_URL` and create a unique
schema. The database user must be allowed to create and drop schemas.

Docker Compose alternative from the repository root:

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infrastructure/compose.yaml up -d postgres
$env:TEST_DATABASE_URL = "postgresql://traffic:traffic_local_only@127.0.0.1:5433/traffic"
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q
```

If Docker or PostgreSQL is unavailable, leave `TEST_DATABASE_URL` unset; those
tests are reported as skipped, not passed.
