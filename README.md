# Predictive Traffic Management System

Monorepo foundation for React/TypeScript, FastAPI, SUMO/TraCI, PostgreSQL, XGBoost,
and future optimization. No simulation, ML model, optimizer, or end-to-end pipeline exists yet.
Read AGENTS.md, docs/architecture.md and docs/interfaces.md before starting module work.

## Layout
apps/frontend and apps/api are user-facing entry points. services/ contains simulation,
ingestion, forecasting and optimization packages. packages/contracts/ holds canonical
schemas and synthetic fixtures. database/migrations/ reserves persistence changes;
infrastructure/ holds local configuration; tests/ holds foundation and contract checks;
docs/decisions/ records cross-module choices.

## Local development (PowerShell, repository root)
Requires Python 3.11+, Node 22.12+, npm, and Git. Docker with Compose is needed only for
PostgreSQL. SUMO is an external prerequisite for future simulation work.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -e "apps/api" -e ".[dev]"
.venv/Scripts/python -m uvicorn traffic_api.main:app --reload --host 127.0.0.1 --port 8000
```

In another shell:
```powershell
npm.cmd install
npm.cmd run dev:frontend
```

On POSIX use `.venv/bin/python` and `npm`. Some Windows Python distributions also create
`.venv/bin/python.exe`; use that path instead of Scripts when present. Windows uses npm.cmd to avoid requiring changes
to PowerShell's script execution policy. API docs are at http://127.0.0.1:8000/docs;
the frontend prints its own local URL and currently displays an unconnected placeholder.

Install only the service you work on, e.g. `.venv/Scripts/python -m pip install -e services/forecasting`.
Optimization currently has no third-party runtime dependencies. TraCI is a client dependency;
installing it does not install the SUMO executable. Match client/server versions later.

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infrastructure/compose.yaml up -d postgres
docker compose --env-file .env -f infrastructure/compose.yaml down
```

The database uses a persistent named volume; down preserves it. Do not use these sample
credentials in production. No schema migrations are implemented yet.

## Checks
```powershell
python tests/check_setup.py
.venv/Scripts/python -m pytest
npm.cmd run check:frontend
npm.cmd run test:contracts
npm.cmd run build:frontend
docker compose --env-file .env.example -f infrastructure/compose.yaml config --quiet
```

The setup check needs only Python's standard library. Pytest validates canonical schemas,
positive/negative contract payloads and API liveness in-process; these are not real service
integration tests. Frontend checks require npm install first. Root dependency ranges are
not locks: Platform should resolve/commit locks before reproducible CI or deployment.
The npm lockfile is included; use `npm.cmd ci` for subsequent installations.
The Node contract tests provide a second validator for the same shared schemas and fixtures.
No system-wide software installation is required by these commands.

Git starts on foundation/bootstrap. Create a reviewed baseline commit before using
`git worktree add ../traffic-ai-simulation -b simulation/runner`. No remote is configured.
