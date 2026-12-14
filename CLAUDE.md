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
- Done: 1-17, 16a, 17a and change 10. Change 10: vehicle and driver mix (decision 0015, no contract change). Scenario format `traffic-ai/scenario@3` adds `demand.vehicle_shares`; each `varied` run draws its share of trucks (4-12%), buses (1-3%), cautious and quick drivers (10-30% each) from its seed (`traffic_simulation/vehicles.py`); arrivals, routes and incidents are unchanged. The shares are assumptions, not real counts. Road storage counts car lengths (7.5 m). A type's `tau` must not be below the step length (SUMO then produces collisions), and every type must be shorter than the 15 m to the `advance` sensor. Step 17a: sensor-only data (decision 0014; new contract `DetectorObservation` 1.0.0). Every incoming lane has two induction loops, `advance` (15 m after the lane start, decision 0015) and `stop` (5 m before the stop line), reporting count, occupancy and speed every 5 s (`traffic_simulation/sensors.py`). Controllers get `Snapshot.sensors` and the estimated `Snapshot.queues` instead of exact lane values (`Snapshot.lanes` is gone; tests prove nothing exact is reachable). Every run writes `detectors.jsonl`, the input for forecasting features. Queue estimates are 1.2 vehicles off on average, 4-5 (too high) for queues of 8+, and too low behind incidents. KPIs, spillback and the dashboard still use exact data; old results are identical. Do not use SUMO's `LAST_STEP_OCCUPANCY` (wrong in the step a car leaves the loop). Step 16a: random, time-varying scenarios (decision 0012, no contract change). Scenario format `traffic-ai/scenario@2` adds `demand.profile` ranges; the registered scenario `varied` (3600 s) draws base rates per entry, one peak, 0-3 surges and 0-1 incidents (a broken-down car blocking a lane) from the run's seed (`traffic_simulation/demand.py`). The seed split lives only in `traffic_simulation/seeds.py`: train 1001-1030, tuning 2001-2010, test 9001-9020. Every run writes `demand.json` (what was drawn; it contains the future, so never a feature or controller input). `low`/`medium`/`high` route files are unchanged (hash-checked). Trucks and driver variety were left out. Step 17: spillback tracking (decision 0013, no contract change). The backend measures each incoming lane's queue extent (stop line to the back of the farthest halted vehicle), and `traffic_simulation.spillback.SpillbackDetector` records events: occupancy ≥ 0.90 starts one, < 0.80 ends it, minimum 5 s. Each event has road, upstream node (`signal`/`entry`), start/end time, peak occupancy and blocked seconds. CLI and API runs write it to `spillback.json`. The extent equals one recomputed from SUMO's own FCD output for every lane and step (FCD timestamps are one step earlier than TraCI's). Seed 42, 600 s: low 0 events, medium 45 (13 between junctions), high 94 (19). Not yet in the API/DB/dashboard (needs a contract). Step 16: congestion indicators (decision 0011, no contract change). Each intersection is green/yellow/red by its longest incoming-lane queue (0–7 / 8–15 / 16+ veh, `apps/frontend/src/data/congestion.ts`), shown as halos on the Network map (congested ones pulse) and as badges/borders plus a "Congested intersections" tile on the Overview; lanes use the same scale. Tested by `tests/frontend-congestion.test.mjs`; a live `medium` run turns all three intersections red. The placeholder shows J1 red, J2 yellow, J3 green. Step 15: the Analytics page charts queue length (mean/max), arrival rate vs throughput and mean delay for the selected intersection (`?intersection=`), one point per KPI window, from `GET /v1/runs/{run_id}/kpis` (`TrafficKpis` 1.0.0, decision 0010): live from memory every 5 s while a run is running/paused, else the run's `kpis.json`; API runs use 60 s windows (`TRAFFIC_KPI_WINDOW_S`); without a run it shows a recorded sample (`apps/frontend/src/data/kpis-sample.json`). Step 14: traffic KPIs per lane/approach/intersection/network (`traffic_simulation.kpis`, decision 0009) in every CLI run's `kpis.json`; checked against a hand-calculated trace and exactly against SUMO's laneData (entered/left/waitingTime) and tripinfo (per-vehicle waitingTime). Milestone 1 (visual working demo) reached at step 13. Step 13: the Runs page starts runs from the browser (scenario, controller, seed, duration from `GET /v1/scenarios`), lists runs (`GET /v1/runs`), and the header pauses/resumes/stops the watched run; `SimulationRun` 1.2.0 records `controller_type` (decision 0008, migration 0004). Step 12: live `SimulationUpdate` messages (contract 1.0.0, decision 0007) over `WS /v1/runs/{run_id}/live`, the same messages in each run's `updates.jsonl`; the dashboard follows a run live via `?run=<id>`. Step 11: the Network page draws the generated network in SVG (`NetworkMap`) from `traffic_simulation.network.layout` JSON (`apps/frontend/src/data/networks/`, drift-checked by `tests/test_network_layouts.py`); corridor with queue colours plus a 3x4 grid preview. Step 10: React dashboard shell (Tailwind 4, React Router 7) with Overview/Network/Runs/Analytics pages on synthetic, contract-valid placeholder data (`apps/frontend/src/data/placeholder.json`, checked by `tests/frontend-placeholder.test.mjs`). Step 9: the API starts, pauses, resumes and stops real SUMO runs over HTTP (`POST /v1/runs`, `POST /v1/runs/{run_id}/commands`, `GET /v1/runs/{run_id}`); runs are in-process threads with live ingestion, paced by `TRAFFIC_SIM_SPEED` (decision 0006). Step 8: Docker Compose stack (postgres, migrate, api; `sim` and `test` profiles), SUMO pinned to 1.28.0 in the image, Python pinned by constraints.txt, CI workflow (decision 0004; first GitHub run green on 2026-12-02). Step 6: `traffic-ingestion follow` ingests a run live in its own process (rows visible in PostgreSQL while SUMO runs). Teleports/collisions are tracked (step 4). YAML scenario configs and the `Controller` interface exist (decision 0002; only `fixed_time` is registered). Networks are code-generated grids (decision 0003; 1x3 corridor byte-identical to the old XML, 3x4 runs in tests). Contracts: `SimulationRun` and `SimulationCommand` are 1.1.0 with pause/resume (decision 0005); versions are per schema.
- Remote: `origin` = https://github.com/K-harsha-vardhan18/traffic-ai. Its `main` is local `integration/phase-1-2` (tracks `origin/main`). New work goes on a feature branch that is merged into `main`, never committed to `main` directly.
- Branches: `integration/phase-1-2` (= `origin/main`) has steps 1-13, the step 4/5/7 fixes, scenarios + Controller, the grid generator, live ingestion, containers + CI (step 8), decision 0005 (pause/resume contracts 1.1.0, migration 0003), HTTP run control (step 9, decision 0006), the dashboard shell (step 10), the network view (step 11), live updates (step 12, decision 0007) and browser run controls (step 13, decision 0008) and traffic KPIs (step 14, decision 0009) and traffic charts (step 15, decision 0010), congestion indicators (step 16, decision 0011) and spillback tracking (step 17, decision 0013). Base: `foundation/bootstrap`. Random scenarios (step 16a, decision 0012) are merged too. Sensor-only data (step 17a, decision 0014) is merged too. `feature/vehicle-mix` adds change 10.
Next: step 18 (forecasting features without future leakage), built from `detectors.jsonl` of `varied` runs over the train and tuning seeds. It includes change 3 (decided: implement): dataset code must refuse test seeds and list the seeds it used (the seed is in each run's `metadata.json`).
Update this section when a step is verified done.

## Working notes (how each step is delivered)
- **Workflow per step:**
  1. Start from up-to-date `integration/phase-1-2` (`git fetch origin --prune`, `git merge --ff-only origin/main`).
  2. Create a `feature/<name>` branch, build the step, and test it.
  3. Commit and push the branch. The maintainer opens and merges the PR on GitHub; the GitHub CLI is not installed.
  4. After the merge, fast-forward `integration/phase-1-2` again.
- **Commits and PRs:** no Claude attribution (no `Co-Authored-By: Claude`, no "Generated with Claude Code").
- **Contract changes:** any change to `packages/contracts/` needs a decision record in `docs/decisions/` and an explicit "approve" first.
- **Before every push:** run the CI checks locally, not just the host tests.
  - **Docker job:** replays each `run:` step of `.github/workflows/ci.yml` with `bash -eo pipefail`. Its smoke steps call `python3`, which on Windows needs a shim on PATH that execs `.venv\Scripts\python.exe`.
  - **Node job:** `npm.cmd run test:contracts` (also runs `tests/frontend-kpis.test.mjs` and `tests/frontend-congestion.test.mjs` on the TypeScript `data/kpis.ts` and `data/congestion.ts` via `--experimental-strip-types`; keep those files' imports type-only), `check:frontend`, `build:frontend`.
  - **Why:** a missing `COPY` in a Dockerfile once broke CI while every host test passed. Repo files that tests read (e.g. `apps/frontend/src/data/networks`) must be copied in `infrastructure/Dockerfile`.
- **Docker Desktop:** never start, reset or reconfigure it yourself; ask the maintainer.
  - Docker Hub "TLS handshake timeout" while the host can reach Docker Hub: ask for a Docker Desktop restart, then retry the pulls.
  - Leave other Compose projects on this machine alone (only project `traffic-ai`).
- **Database tests on the host:** a throwaway PostgreSQL 17 (`initdb` + `pg_ctl`, both on PATH) on 127.0.0.1:55432, user `postgres`, databases `traffic_test` (set `TEST_DATABASE_URL`) and `api_demo`.
  - Start it with `pg_ctl -D <datadir> -l <logfile> -o "-p 55432 -h 127.0.0.1" -w start > <file>`.
  - Redirect to a file, never pipe `pg_ctl` output: a pipe keeps the shell waiting forever.
- **Pitfalls:**
  - Never import `conftest` by name; API test helpers live in `apps/api/tests/api_helpers.py`.
  - Some files are CRLF: edit with exact-match tools, not heredoc rewrites.
  - SUMO checks: `TraCIBackend(directory, lane_data_period_s=..., tripinfo_output=True)` writes SUMO's own laneData/tripinfo, which can be used as an independent reference.

## Rules
- Work one plan step at a time; a step is done only when its "Done when" is demonstrably true (run it / test it).
- Before starting a step, check "Changes the maintainer decides on" (changes 1-11, with the step each is due at) in `docs/PROJECT_PLAN.md`. If an undecided change is due at that step, explain it in plain language, ask "implement or skip?", and wait for the answer. Never implement or skip one on your own.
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
- Evaluation and ML use generated scenarios over many seeds with a held-out test seed set; low/medium/high are regression/demo scenarios only.
- Controllers and ML features use only sensor data (detector counts/occupancy/speed, signal state, time, static network facts), never exact SUMO state; ground truth is for evaluation only. Enforced for controllers since step 17a (decision 0014); forecasting code must read `detectors.jsonl`, never `observations.jsonl` or `demand.json`, for features.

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
