# Ingestion

Owner: Ingestion. Install independently with
`python -m pip install -e services/ingestion` from the repository root.

This module validates and persists canonical v1.0.0 `TrafficObservation`
payloads in PostgreSQL. Shared schemas in `packages/contracts` are loaded at
runtime and are never copied or modified.

## Local setup

From this worktree, using standard CPython 3.12:

```powershell
# Use the Python launcher when available.
py -3.12 -m venv .venv

# If the launcher is unavailable, use the standard CPython executable directly:
# & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv

.\.venv\Scripts\python.exe -m pip install -e "services/ingestion"
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q
```

The unit tests need no database. Set `TEST_DATABASE_URL` to run the PostgreSQL
tests as described below.

## What is implemented

- Schema validation with format checking and unknown-field rejection.
- Domain checks: finite numbers, `queue_length_vehicles <= vehicle_count`,
  zero mean speed on empty lanes, and canonical UUIDs.
- `SimulationRun` registration and lifecycle status updates.
- Parameterized PostgreSQL batch inserts inside the caller's transaction.
- Idempotent duplicate `observation_id` handling.
- Clear rejection of conflicting duplicate IDs and duplicate natural keys
  (`run_id`, `lane_id`, `simulation_time_s`).
- Out-of-order observation insertion and replay; no chronological insertion
  requirement is imposed.
- Historical queries by run, lane, intersection, and simulation-time window,
  with a truncation warning, `--all` paging, and a "last N seconds" query.
- Separate non-contract storage for Module 1 `metadata.json`/`summary.json`.

## Database setup

Apply the schema with the Data-owned migration runner:

```powershell
.\.venv\Scripts\python.exe -m database.migrate --database-url $env:DATABASE_URL
```

If `DATABASE_URL` is already set, omit `--database-url`.

## CLI

```powershell
# Register a canonical SimulationRun JSON payload
.\.venv\Scripts\python.exe -m traffic_ingestion register-run --file SimulationRun.json

# Ingest canonical observations; --run-id is optional but recommended
.\.venv\Scripts\python.exe -m traffic_ingestion ingest `
    --file artifacts/medium-42/observations.jsonl `
    --run-id 00000000-0000-4000-8000-000000000001

# Store Module 1 artifacts separately from the canonical run
.\.venv\Scripts\python.exe -m traffic_ingestion import-run-metadata `
    --run-id 00000000-0000-4000-8000-000000000001 `
    --metadata-file artifacts/medium-42/metadata.json `
    --summary-file artifacts/medium-42/summary.json

# Historical queries
.\.venv\Scripts\python.exe -m traffic_ingestion query `
    --run-id 00000000-0000-4000-8000-000000000001 `
    --lane W_J1_0 --from 0 --to 600 --format json
# Every observation in the last 5 minutes of the run (never truncated)
.\.venv\Scripts\python.exe -m traffic_ingestion recent --run-id <uuid> --seconds 300
.\.venv\Scripts\python.exe -m traffic_ingestion latest --run-id <uuid>
.\.venv\Scripts\python.exe -m traffic_ingestion stats --run-id <uuid>
.\.venv\Scripts\python.exe -m traffic_ingestion list-runs
```

Lane IDs are SUMO lane IDs from the corridor network, `<from>_<to>_<index>`
(for example `W_J1_0`, `J1_J2_0`, `N2_J2_0`).

`query` returns at most `--limit` rows (default 1000). When more rows match, it
prints a warning to stderr with the `--offset` to continue from; pass `--all`
to page through every match. `recent` anchors on the run's latest simulation
time T and returns every row in `(T - seconds, T]`, so 300 s at 1 s steps is
exactly 300 samples per lane.

`python -m traffic_ingestion` and the `traffic-ingestion` console script are
equivalent after an editable install.

## Duplicate and conflict semantics

- Same `observation_id` with identical contents: skipped and counted as a
  duplicate.
- Same `observation_id` with different contents: rejected.
- Same run/lane/simulation time with a different `observation_id`: rejected.
- Duplicate rows inside one batch are deduplicated before insertion.
- A batch must contain exactly one `run_id`.
- The run must exist before observations are ingested.

A batch is atomic: on a validation or conflict error, the caller must roll back
the transaction. The CLI connection context does this automatically.

## Tests

Unit tests do not require PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q
```

PostgreSQL integration tests run only when `TEST_DATABASE_URL` is set. They
create a unique schema, apply migrations, and drop the schema afterwards:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres:your_password@127.0.0.1:5432/postgres"
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q
```

If `TEST_DATABASE_URL` is not set, integration tests are reported as skipped,
not passed. If the variable is set but the database is unreachable, the tests
fail so a broken configuration is not hidden.

### Temporary PostgreSQL cluster without Docker

This works when PostgreSQL 17 is installed but its existing service credentials
are unavailable. It creates an isolated cluster in the temporary directory:

```powershell
$pgbin = "C:\Program Files\PostgreSQL\17\bin"
$base = Join-Path $env:TEMP ("traffic-ai-pg-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$data = Join-Path $base "data"
New-Item -ItemType Directory -Path $base | Out-Null
& "$pgbin\initdb.exe" -D $data -U postgres -A trust --no-locale -E UTF8
& "$pgbin\pg_ctl.exe" -D $data -l "$data\server.log" -o "-p 55432 -h 127.0.0.1" start
& "$pgbin\createdb.exe" -h 127.0.0.1 -p 55432 -U postgres traffic_test
$env:TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:55432/traffic_test"
.\.venv\Scripts\python.exe -m pytest services/ingestion/tests -q -ra

& "$pgbin\pg_ctl.exe" -D $data stop -m fast
Remove-Item -Recurse -Force $base
```

## Contract boundary

`TrafficObservation` and `SimulationRun` query results contain only the fields
defined by the v1.0.0 schemas. `ingested_at`, `created_at`, and the
`simulation_run_metadata` sidecar are internal and are not returned as contract
payloads.
