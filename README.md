# Predictive Traffic Management System

Predictive traffic-signal control on SUMO: React/TypeScript, FastAPI, SUMO/TraCI, PostgreSQL,
XGBoost and optimization. Implemented so far (plan steps 1-29 and 25a, see CLAUDE.md Status): code-generated
SUMO grid networks, random scenarios, road sensors, live PostgreSQL ingestion, run control over HTTP,
a live dashboard, arrival forecasts with XGBoost, a queueing model checked against SUMO, a predictive
controller that uses both and keeps cars out of full roads between junctions, selectable on the Runs page,
and five controllers to compare it with (fixed, Webster, reactive, Max-Pressure, SUMO's actuated). Two
networks: a corridor of 3 signals and a grid of 12 with left-turn lanes (`grid`, and `grid-jam` with 2-3 times
the traffic, where jams spread from road to road).

**Results** (step 28, 20 held-out test seeds, both driving models; full report with charts:
[docs/results/step-28/report.md](docs/results/step-28/report.md)): on the 12-signal grid the predictive
controller has the lowest delay of all six on every seed (8-10 s less per vehicle than SUMO's
actuated signals). On the corridor it ties with actuated and beats the other four. On the overloaded grid Webster's
fixed plan beats it by 11-12 s, although it keeps jams from spreading far better than actuated and reactive
control. The ranking hardly changes when SUMO's car-following model is switched from Krauss to IDM. Every
detector works perfectly in these runs (no sensor faults).

Read AGENTS.md, CLAUDE.md, docs/architecture.md and docs/interfaces.md before starting module work.

## Online demo
https://k-harsha-vardhan18.github.io/traffic-ai/ is the dashboard with recorded simulations, nothing to install:
nine recorded hours (three controllers on the same cars in three scenarios, one of which the AI loses) and one recorded round
of the game. Starting your own runs and playing the game need the setup below. The recordings are in
`apps/frontend/demo` (decision 0028); every merge into `main` publishes the demo again.

## Quick start with Docker (recommended)
Needs only Git and Docker Desktop (Compose v2). SUMO 1.28.0 and every Python dependency are
pinned inside the images (`constraints.txt`, `infrastructure/Dockerfile`).

```powershell
Copy-Item .env.example .env
# PostgreSQL + migrations + API (http://127.0.0.1:8000/healthz, docs at /docs)
docker compose --env-file .env -f infrastructure/compose.yaml up -d --build --wait
# One simulation, ingested into PostgreSQL live while it runs (SCENARIO: low, medium, high, varied, grid, grid-jam)
$env:SCENARIO = "low"; docker compose --env-file .env -f infrastructure/compose.yaml --profile sim run --rm simulate --duration 120
# Look at the data
docker compose --env-file .env -f infrastructure/compose.yaml exec postgres psql -U traffic -d traffic -c "SELECT run_id, scenario_id, status FROM simulation_runs"
# Full Python test suite against the stack's PostgreSQL, with real SUMO
docker compose --env-file .env -f infrastructure/compose.yaml --profile test run --rm test
# Stop (keeps data); add -v to also delete the database and run volumes
docker compose --env-file .env -f infrastructure/compose.yaml down
```

The Compose project is named `traffic-ai`, so it does not touch other Compose projects. Host
ports are loopback-only: PostgreSQL on 5433 (avoids a local PostgreSQL on 5432) and the API on
8000; change `POSTGRES_PORT`/`API_PORT` in `.env` if needed. Run outputs live in the `runs`
volume. CI (`.github/workflows/ci.yml`) runs these same commands.

### Control a run from the browser
`npm.cmd ci`, then `npm.cmd run dev:frontend` and open http://127.0.0.1:5173/runs: pick a scenario
and controller, press **Start and watch**, then pause, resume or stop from the header. The
dev server forwards API calls to the stack's API on port 8000. **Analytics** (or **Charts** in
the run list) shows queue length, arrival rate vs throughput and mean delay per intersection,
one point per 60 s window (`TRAFFIC_KPI_WINDOW_S`), refreshed while the run is live.
**Forecasts** shows how many vehicles the model expects at each approach, with a range, next to
the number that really arrived. Choose the scenario `varied` for the kind of traffic the model was
trained on; runs with a test seed (9001-9020) get no forecasts.

### Beat the AI
Open **Beat the AI** (http://127.0.0.1:5173/play): you run one junction for three minutes and decide only when
a green ends (button or space bar), while the predictive controller runs the same junction with the same cars.
The lower total delay wins; afterwards both sides are replayed next to each other. A round number (1-999)
always gives the same cars. It is a game, not an evaluation: one round can be luck, and over 40 rounds the AI
was level with a simple rule that never looks away (decision 0027).

### Control a run over HTTP
With the stack up, the API starts SUMO runs itself and stores their data live
(`docs/interfaces.md`, decision 0006). Runs are paced at 10x real time by default
(`TRAFFIC_SIM_SPEED` in `.env`; 0 = as fast as possible).

```powershell
$api = "http://127.0.0.1:8000"; $run = [guid]::NewGuid().ToString()
Invoke-RestMethod -Method Post "$api/v1/runs" -ContentType "application/json" -Body (@{
    schema_version = "1.2.0"; run_id = $run; scenario_id = "low"; controller_type = "fixed_time"; seed = 42
    duration_s = 300; step_length_s = 1; status = "created" } | ConvertTo-Json)
function Send-RunCommand($action) {
    Invoke-RestMethod -Method Post "$api/v1/runs/$run/commands" -ContentType "application/json" -Body (@{
        schema_version = "1.1.0"; run_id = $run; command_id = [guid]::NewGuid().ToString()
        action = $action } | ConvertTo-Json)
}
Send-RunCommand start    # then: pause, resume, stop
# Watch it live: npm.cmd run dev:frontend, then open http://127.0.0.1:5173/?run=$run
Invoke-RestMethod "$api/v1/runs/$run"
Invoke-RestMethod "$api/v1/runs/$run/kpis"   # TrafficKpis: queues, rates, delay per window
Invoke-RestMethod "$api/v1/runs/$run/forecasts?horizon_s=60"   # ForecastReport: predicted and real arrivals
```

## Layout
apps/frontend and apps/api are user-facing entry points. services/ contains simulation,
ingestion, forecasting and optimization packages. packages/contracts/ holds canonical
schemas and synthetic fixtures. database/migrations/ reserves persistence changes;
infrastructure/ holds local configuration; tests/ holds foundation and contract checks;
docs/decisions/ records cross-module choices.

## Local development (PowerShell, repository root)
For working on the code without containers. Requires Python 3.11+ (3.12 used), Node 22.12+, npm,
Git, and SUMO 1.28.0 on PATH for simulation work. Install with `-c constraints.txt` for the exact
versions used in containers and CI. CLAUDE.md lists the full set of commands.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -c constraints.txt -e services/simulation -e services/ingestion -e "services/forecasting[model]" -e services/optimization -e apps/api -e ".[dev]"
# Run endpoints need PostgreSQL (DATABASE_URL, migrated) and SUMO; /healthz works without them.
.venv/Scripts/python -m uvicorn traffic_api.main:app --host 127.0.0.1 --port 8000
```

In another shell:
```powershell
npm.cmd install
npm.cmd run dev:frontend
```

On POSIX use `.venv/bin/python` and `npm`. Some Windows Python distributions also create
`.venv/bin/python.exe`; use that path instead of Scripts when present. Windows uses npm.cmd to avoid requiring changes
to PowerShell's script execution policy. API docs are at http://127.0.0.1:8000/docs;
the frontend prints its own local URL (http://127.0.0.1:5173) and shows the dashboard shell
with synthetic placeholder data (apps/frontend/README.md).

Install only the service you work on, e.g. `.venv/Scripts/python -m pip install -e services/simulation`
(`services/forecasting` and `services/optimization` also need `services/simulation` in the same
command; `apps/api` needs simulation, ingestion and forecasting). TraCI is a client dependency;
installing it does not install the SUMO executable. Match client/server versions later.

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infrastructure/compose.yaml up -d postgres
docker compose --env-file .env -f infrastructure/compose.yaml down
```

The database uses a persistent named volume; down preserves it. Do not use these sample
credentials in production. Apply migrations with `python -m database.migrate`.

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
positive/negative contract payloads and API liveness in-process. The SUMO/PostgreSQL integration
tests under tests/, services/ and apps/api/tests (including run control over HTTP) need
`TEST_DATABASE_URL` and SUMO and otherwise skip; CI fails if any of them skip. Frontend checks require npm install first.
Python versions are pinned in `constraints.txt`; the npm lockfile is included (`npm.cmd ci`).
The Node contract tests provide a second validator for the same shared schemas and fixtures.
No system-wide software installation is required by these commands.

Integrated work is on `main` at https://github.com/K-harsha-vardhan18/traffic-ai (local branch
`integration/phase-1-2` tracks it). New work goes on feature branches merged into `main`;
CI runs on every push and pull request.
