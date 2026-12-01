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
- Done: 1, 2, 3, 4, 5, 7. Teleports/collisions are tracked (step 4). YAML scenario configs and the `Controller` interface exist (decision 0002; only `fixed_time` is registered). Networks are code-generated grids (decision 0003; 1x3 corridor byte-identical to the old XML, 3x4 runs in tests). Still open rule: SUMO not pinned.
- Not met: 6 (post-run file import only, not during a simulation), 8 (compose has only PostgreSQL; no backend/SUMO containers, no CI).
- Branches: `integration/phase-1-2` has steps 1-7, the step 4/5/7 fixes, and scenarios + Controller; `feature/network-generator` adds the grid generator (99 Python + 5 Node contract tests pass with real SUMO and PostgreSQL). Base: `foundation/bootstrap`.
Next: fix the Phase 1-2 gaps, then Phase 3.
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
(Fill in as they're established: start services, run simulation, run tests, run benchmark.)
