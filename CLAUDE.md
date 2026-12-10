# Traffic Signal AI

@AGENTS.md

The AGENTS.md rules above (ownership, git isolation, shared contracts, validation and
handoff) always apply. The rules below are added on top of them. If the two ever
conflict, stop and ask the user.

Predictive traffic-signal control built on SUMO. Full 30-step plan with "Done when" criteria: see `docs/PROJECT_PLAN.md`. Read it before starting any step.

## Layout
apps/api/ (FastAPI) · apps/frontend/ (React + TS + Tailwind) · services/simulation/ + infrastructure/simulation/ (SUMO + TraCI) · services/ingestion/ · services/forecasting/ (XGBoost) · services/optimization/ · database/ (migrations) · packages/contracts/ (JSON Schemas) · tests/ (cross-module) · infrastructure/compose.yaml

## Status
Audited 2026-12-01 (details: `docs/audit-phase-1-2.md`):
- Done: 1-14. Step 14: traffic KPIs per lane/approach/intersection/network (`traffic_simulation.kpis`, decision 0009) in every CLI run's `kpis.json`; checked against a hand-calculated trace and exactly against SUMO's laneData (entered/left/waitingTime) and tripinfo (per-vehicle waitingTime). Milestone 1 (visual working demo) reached at step 13. Step 13: the Runs page starts runs from the browser (scenario, controller, seed, duration from `GET /v1/scenarios`), lists runs (`GET /v1/runs`), and the header pauses/resumes/stops the watched run; `SimulationRun` 1.2.0 records `controller_type` (decision 0008, migration 0004). Step 12: live `SimulationUpdate` messages (contract 1.0.0, decision 0007) over `WS /v1/runs/{run_id}/live`, the same messages in each run's `updates.jsonl`; the dashboard follows a run live via `?run=<id>`. Step 11: the Network page draws the generated network in SVG (`NetworkMap`) from `traffic_simulation.network.layout` JSON (`apps/frontend/src/data/networks/`, drift-checked by `tests/test_network_layouts.py`); corridor with queue colours plus a 3x4 grid preview. Step 10: React dashboard shell (Tailwind 4, React Router 7) with Overview/Network/Runs/Analytics pages on synthetic, contract-valid placeholder data (`apps/frontend/src/data/placeholder.json`, checked by `tests/frontend-placeholder.test.mjs`). Step 9: the API starts, pauses, resumes and stops real SUMO runs over HTTP (`POST /v1/runs`, `POST /v1/runs/{run_id}/commands`, `GET /v1/runs/{run_id}`); runs are in-process threads with live ingestion, paced by `TRAFFIC_SIM_SPEED` (decision 0006). Step 8: Docker Compose stack (postgres, migrate, api; `sim` and `test` profiles), SUMO pinned to 1.28.0 in the image, Python pinned by constraints.txt, CI workflow (decision 0004; first GitHub run green on 2026-12-02). Step 6: `traffic-ingestion follow` ingests a run live in its own process (rows visible in PostgreSQL while SUMO runs). Teleports/collisions are tracked (step 4). YAML scenario configs and the `Controller` interface exist (decision 0002; only `fixed_time` is registered). Networks are code-generated grids (decision 0003; 1x3 corridor byte-identical to the old XML, 3x4 runs in tests). Contracts: `SimulationRun` and `SimulationCommand` are 1.1.0 with pause/resume (decision 0005); versions are per schema.
- Remote: `origin` = https://github.com/K-harsha-vardhan18/traffic-ai. Its `main` is local `integration/phase-1-2` (tracks `origin/main`). New work goes on a feature branch that is merged into `main`, never committed to `main` directly.
- Branches: `integration/phase-1-2` (= `origin/main`) has steps 1-13, the step 4/5/7 fixes, scenarios + Controller, the grid generator, live ingestion, containers + CI (step 8), decision 0005 (pause/resume contracts 1.1.0, migration 0003), HTTP run control (step 9, decision 0006), the dashboard shell (step 10), the network view (step 11), live updates (step 12, decision 0007) and browser run controls (step 13, decision 0008). Base: `foundation/bootstrap`. `feature/traffic-kpis` adds step 14.
Next: step 15 (traffic charts: queue lengths, arrival rates, waiting-time trends per intersection).
Update this section when a step is verified done.

## Rules
- Work one plan step at a time; a step is done only when its "Done when" is demonstrably true (run it / test it).
- Pin the SUMO version; everything must run reproducibly via Docker Compose.
- Every simulation is driven by a YAML scenario config (network, demand, seed, duration, controller). Same seed + config => identical results.
- All signal controllers implement one `Controller` interface so they run on identical scenarios.
- Networks are generated from code (configurable grid), never hand-drawn, so 3 and 10+ intersections use the same generator.
- The control loop reads live state from memory. PostgreSQL writes are asynchronous and never on the control path.
- Live WebSocket messages and recorded-replay data use the same schema (needed for the browser demo mode).
- Always track SUMO teleports/collisions; report them in every evaluation.
- ML: no future leakage; split train/test by scenario and seed; always report naive baselines (persistence, moving average) next to model MAE.
- Evaluation baselines must include fixed-time (Webster-optimized), SUMO actuated, Max-Pressure, and the reactive controller, over multiple seeds with confidence intervals.
- Add tests with each step, not at the end. Keep CI green.
- Be honest in results: report scenarios where predictive control does not win.

## Commands
Docker (recommended; needs only Docker Desktop): `Copy-Item .env.example .env`, then with `$C = "docker compose --env-file .env -f infrastructure/compose.yaml"`:
- Start stack: `Invoke-Expression "$C up -d --build --wait"` (PostgreSQL on 127.0.0.1:5433, API on 127.0.0.1:8000)
- Simulate + ingest live: `$env:SCENARIO="medium"; Invoke-Expression "$C --profile sim run --rm simulate"`
- Control a run over HTTP: see README "Control a run over HTTP" (`POST /v1/runs`, then `start`/`pause`/`resume`/`stop` commands)
- Tests in container: `Invoke-Expression "$C --profile test run --rm test"`
- Stop: `Invoke-Expression "$C down"` (add `-v` to delete this project's volumes)

Host (no containers): PowerShell, from the repository root; `.venv` is standard CPython 3.12 with the API, simulation and
ingestion packages installed editable. SUMO 1.28.0 must be on PATH (or set SUMO_HOME).
- Install: `.venv\Scripts\python.exe -m pip install -c constraints.txt -e ".[dev]" -e services/simulation -e "services/ingestion[test]" -e apps/api`
- Migrate: `.venv\Scripts\python.exe -m database.migrate` (uses `DATABASE_URL`)
- Frontend: `npm.cmd ci`, then `npm.cmd run dev:frontend` (http://127.0.0.1:5173); checks `npm.cmd run check:frontend` and `npm.cmd run build:frontend`
- Run a simulation: `.venv\Scripts\python.exe -m traffic_simulation --scenario medium --output artifacts/<new-dir>`
- Ingest it live (separate terminal): `.venv\Scripts\python.exe -m traffic_ingestion follow --run-dir artifacts/<same-dir>`
- Query the last 5 minutes: `.venv\Scripts\python.exe -m traffic_ingestion recent --run-id <uuid> --seconds 300`
- API with run control: `$env:DATABASE_URL=...; .venv\Scripts\python.exe -m uvicorn traffic_api.main:app --host 127.0.0.1 --port 8000` (`TRAFFIC_SIM_SPEED`, `TRAFFIC_RUNS_DIR`, `TRAFFIC_MAX_ACTIVE_RUNS`)
- Tests: `.venv\Scripts\python.exe -m pytest tests services/simulation/tests services/ingestion/tests apps/api/tests -ra` (set `TEST_DATABASE_URL` for DB tests; without it they skip), plus `npm.cmd run test:contracts` (schemas, fixtures and the dashboard placeholder data)
- Benchmark: not built yet (plan step 28).
