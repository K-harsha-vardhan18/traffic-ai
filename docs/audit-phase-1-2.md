# Audit: Phases 1-2 (steps 1-8) — 2026-12-01

Each step in `docs/PROJECT_PLAN.md` was checked against its "Done when" criterion by
running it on this machine (Windows, CPython 3.12.10, Node 22.15.1, SUMO 1.28.0,
TraCI 1.28.0, PostgreSQL 17). The rules in `CLAUDE.md` were checked too, where they apply.
All outputs went to a temporary directory. No repository files were changed by the audit.

## Summary

| Step | Verdict | Where the work lives |
| --- | --- | --- |
| 1 Initialize repository | **Done** | `foundation/bootstrap` (committed) |
| 2 3-intersection network | **Done** (criterion); rule gaps | `feature/sumo-simulation` (committed) |
| 3 Simulation runner | **Done** (criterion); rule gaps | `feature/sumo-simulation` (committed) |
| 4 Traffic measurements | **Done** (criterion); rule gaps | `feature/sumo-simulation` (committed) |
| 5 PostgreSQL schema | **Partial** | `feature/data-ingestion` (**uncommitted**) |
| 6 Ingestion pipeline | **Not met** | `feature/data-ingestion` (**uncommitted**) |
| 7 Historical queries | **Partial** | `feature/data-ingestion` (**uncommitted**) |
| 8 Containerize services | **Not met** | — |

The three branches have never been merged. No single checkout contains steps 1-7 together.

## Evidence per step

### 1. Initialize repository — Done
- `python tests/check_setup.py`: PASS. `pytest`: 6 passed. Node contract tests: 5/5.
  `tsc --noEmit`: pass. Vite production build: pass.
- Notes: the layout is `apps/api`, `apps/frontend` and `services/*`, not the plan's `backend/` and `ml/`;
  these are equivalent. **No CI exists** (the plan's review recommendations want CI from Phase 1).
  The Starlette/httpx deprecation warning and the npm audit advisory
  (GHSA-fc5q-39xc-vjpf, no fix available) remain open.

### 2. 3-intersection network — Done for the criterion
- A fresh 600 s headless run (medium, seed 42) compiled the network with signals J1, J2 and J3,
  measured 12 incoming lanes, and cycled all 6 phases at every junction.
  146 vehicles drove the full corridor through all three intersections and arrived.
  Earlier, the user confirmed in SUMO-GUI that vehicles move through all three junctions;
  the GUI was not reopened in this audit.
- Rule gaps:
  - **The network is hand-written plain XML** (`corridor.nod.xml`/`edg.xml`), not generated from code.
    `CLAUDE.md` requires a configurable generator shared with step 26.
  - Roads are a single lane. "Medium" demand is already oversaturated:
    785 vehicles were scheduled but only 647 were inserted (about 18% never entered),
    and 292 were still in the network at 600 s.

### 3. Simulation runner — Done for the criterion
- `python -m traffic_simulation --scenario medium --duration 600 --seed 42 --output …`
  ran with no interaction (exit 0). start/step/pause/resume/stop exist in the Python API,
  with tests. The 21 simulation and foundation tests pass, including the real-SUMO
  same-seed reproducibility test.
- Results match the previously recorded run exactly (647 departed, 355 completed,
  75.2676 s mean wait), which confirms reproducibility.
- Rule gaps:
  - **No YAML scenario config.** Scenarios are CLI flags plus a hard-coded `DEMAND` dict.
  - **No `Controller` interface.** Only netconvert's static programs exist.
  - **SUMO version is not pinned** (`traci>=1.20,<2`).

### 4. Traffic measurements — Done for the criterion
- One run produced 7,200 timestamped observations (12 lanes × 600 s, simulation seconds).
  Fields cover per-lane vehicle counts, queue lengths and mean speed (contract file),
  plus per-lane waiting time, occupancy and signal phase/state per junction (diagnostics file).
- Rule gaps:
  - **Teleports are disabled (`--time-to-teleport -1`) and collisions are not tracked.**
    `CLAUDE.md` requires both to be tracked and reported. With teleports off, gridlock
    is not flagged; the run simply holds vehicles in place.
  - Waiting time and signal phases appear only in the non-contract diagnostics file.

### 5. PostgreSQL schema — Partial
- `python -m database.migrate` on an empty database created `simulation_runs`,
  `traffic_observations`, `simulation_run_metadata` and `schema_migrations`.
  Re-running it reported "No pending migrations".
- **Missing tables the plan requires: intersections, lanes, forecasts, signal decisions.**
- All of this work is uncommitted in the `traffic-ai-ingestion` worktree.

### 6. Ingestion pipeline — Not met
- What works: 54 tests passed against a real PostgreSQL database, with no skips.
  Loading the real 7,200-row file inserted 7,200 rows. Re-loading it inserted 0 and
  counted 7,200 duplicates, so loading is idempotent. Validation and batching work.
- **Criterion not met:** observations reach PostgreSQL only through a file import after the run
  finishes. Nothing writes them during a simulation. Per `CLAUDE.md`, live writes must be
  asynchronous and kept off the control path.

### 7. Historical queries — Partial
- Queries by run, intersection, lane and time range work. For example, J2 between 300 and 600 s
  returned 1,204 rows across its 4 lanes.
- **The default `--limit 1000` silently truncates.** "Last 5 minutes" (300-600 s) returned 1,000 rows
  instead of 3,612, with no warning. There is no "last N seconds" query; the caller must
  compute `--from` and raise `--limit` by hand. Both time bounds are inclusive,
  so 300-600 s returns 301 samples per lane.

### 8. Containerize services — Not met
- `infrastructure/compose.yaml` defines **only PostgreSQL**. There is no backend service
  and there are no Dockerfiles. SUMO is not containerized or pinned in Docker; it is
  documented only as a manual Windows install.
- `docker compose config` is valid. The Docker engine was not running, so `up` was not tested.
- On this machine, the installed PostgreSQL 17 service already listens on port 5432,
  which is the default compose port. `up` with `.env.example` would hit a port conflict.

## Follow-up fixes — 2026-12-01 (branch `fix/phase-1-2-quick-gaps`)

| Step | Was | Now | Evidence |
| --- | --- | --- | --- |
| 4 | Teleports/collisions untracked | **Tracked** | `summary.json` reports `teleports_started`, `colliding_vehicles`, `time_to_teleport_s`; per-step IDs in diagnostics. New real-SUMO test: high demand with `--time-to-teleport 10` counts > 0 teleports. Default run unchanged (647/355/75.27 s; 0 teleports, 0 collisions). |
| 5 | Partial | **Done** | Migration `0002` adds `intersections`, `lanes` (keyed by `network_id`), `traffic_forecasts`, `signal_decisions` (canonical v1.0.0 fields). An empty DB migrates to all 8 tables. Contract fixtures round-trip; keys and checks reject bad rows. Nothing writes to these tables yet. |
| 7 | Partial | **Done** | `recent --seconds 300` on the real run returns 3,600 rows (12 lanes × 300 s, t = 301-600). `query` now warns on stderr when truncated and supports `--all` (3,612 rows for 300-600 s inclusive). |

Tests: 77 Python tests passed (6 foundation, 17 simulation, 54 ingestion), plus 5 Node contract tests,
with real SUMO 1.28.0 and PostgreSQL 17 and no skips. Still open: steps 6 and 8,
and the steps 2-3 rule gaps (YAML scenario config, `Controller` interface, generated network, pinned SUMO).

## Follow-up — scenario configs and Controller interface (branch `feature/scenario-controller`)

Steps 2-3 rule gaps "no YAML scenario config" and "no `Controller` interface" are closed
(docs/decisions/0002). On the same scenario, `fixed_time` gives a 30 s green and a
test controller holds it to 45 s through the interface; commands during yellow are
rejected. Registered `medium` reproduces the audit run exactly, and its demand file is
byte-identical. 92 Python tests and 5 Node contract tests pass. Still open: a code-generated
network, a pinned SUMO version, and steps 6 and 8.

## Follow-up — code-generated networks (branch `feature/network-generator`)

The step 2 rule gap "hand-written network" is closed (docs/decisions/0003). One grid
generator builds every network. Its 1 x 3 output is byte-identical to the original
corridor XML, and the compiled network, demand and observations of `medium` match the audit run.
A 3 x 4 grid (12 signals, 48 lanes) runs in real SUMO with vehicles at every junction.
99 Python tests and 5 Node contract tests pass. Still open: a pinned SUMO version, and steps 6 and 8.

## Follow-up — live ingestion (branch `feature/live-ingestion`)

**Step 6 is now Done.** `traffic-ingestion follow` runs in its own process, tails the run
directory, and commits validated batches during the run. Demo (high scenario): an independent
`psql` query saw 108 → 696 → 1,404 → 2,064 → 2,520 rows with status `running` while SUMO was still
running. Both processes then exited 0, with 7,200 rows and status `completed`. A real-SUMO root
test asserts rows are in PostgreSQL before the simulation ends. A stalled run is marked failed.
109 Python tests and 5 Node contract tests pass. Still open: step 8 (Compose, CI) and a pinned SUMO version.

## Follow-up — containers, pinning and CI (branch `feature/containers-ci`)

**Step 8 is now Done.** From an empty project, `docker compose up -d --build --wait` starts
PostgreSQL, applies migrations and serves a healthy API. The `simulate` profile runs SUMO
1.28.0 in the container and ingests it live: medium/seed 42 gives 647/355/75.2676 s, identical
to the Windows host, with 7,200 rows and status `completed` in PostgreSQL. The `test` profile
passes 109 Python tests with no skips. Found and fixed along the way: the SUMO wheel needed six
system libraries, and the first build check missed that because of a pipe. The build now fails
if SUMO cannot run. The CI workflow mirrors these commands. It had not run on GitHub at the time of this audit;
its first GitHub run (2026-12-02, commit `08b4fa6`) passed.
**All Phase 1-2 steps (1-8) are Done.**

## Suggested order before Phase 3
1. Review and commit the ingestion worktree, then merge the branches so one checkout has steps 1-7.
2. Fix the quick gaps: query truncation and a "last N seconds" query (step 7);
   the missing schema tables (step 5); teleport and collision tracking (step 4).
3. Add the foundations Phase 3 depends on: a YAML scenario config, a `Controller` interface
   and a code-generated network (steps 2-3 rules).
4. Live asynchronous ingestion during a run (step 6).
5. Compose with backend and pinned SUMO images, plus CI (step 8 and the Phase 1 CI recommendation).
