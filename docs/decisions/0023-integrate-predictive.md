# 0023 — Integrating predictive control

Status: **accepted** 2026-12-20 (approved by the maintainer). No shared contract changes.
Covers step 25: "Integrate predictive control: forecasting + queueing + optimization + TraCI in a repeated loop.
*Done when:* the full controller runs without manual intervention."

## Context
The loop itself exists since step 23: every 5 s the `predictive` controller reads the sensors, forecasts
arrivals, estimates the queues, tries about 200 plans per junction and sets the current green. It runs from
the command line, in `compare` and in `tune`. What is missing:

1. **The API and the Runs page do not offer it.** `controller_catalog()` lists only the controllers of
   `traffic_simulation`; `predictive` comes from `traffic_optimization` through an entry point.
2. **A test seed fails late.** The API accepts a `predictive` run on a test seed and the run fails when it
   starts (`HeldOutSeedError`), instead of being refused when it is created.
3. **One error stops the run.** An exception anywhere in the controller (forecast, queue estimate, planner)
   makes the whole run fail. A real signal controller must never stop the junctions.
4. **Nobody can see what the controller did:** how long its decisions took, and whether it ever failed.

## What was measured
`predictive`, tuning seed 2001, on this machine (one process):

| Run | Decisions | Time per decision: mean / 99% / longest | Simulation step, mean |
| --- | --- | --- | --- |
| `varied`, 3600 s | 719 | 106 / 232 / 758 ms | 35 ms |
| `high`, 900 s | 179 | 102 / 158 / 921 ms | 42 ms |
| 3x4 grid, `medium`, 900 s | 179 | 738 / 999 / 1041 ms | 195 ms |

The API runs at 10 times real time by default (`TRAFFIC_SIM_SPEED`): a decision has 500 ms. On the corridor
that is more than twice what 99% of decisions need, and longer ones are rare (the run then falls behind by that much). On the
3x4 grid a run would go slower than asked; the API has no grid scenario, and step 26 deals with speed on
larger networks.

## Decision

### 1. The catalog offers every installed controller
`controller_catalog()` uses `all_controllers()` (the entry points included), so the Runs page offers
`predictive` with its description. `apps/api` depends on `traffic-optimization`, as the Docker image and the
install command already have it.

### 2. Test seeds are refused when the run is created
`POST /v1/runs` answers 422 for a controller that may not run test seeds (`may_run_test_seeds = False`) and a
test seed (change 3). The Runs page shows the message. Other controllers on test seeds keep working as today.

### 3. A failed decision falls back to the signal programs
If a decision of `predictive` raises an exception, the controller returns no command for that decision: the
signals go on with their own program (30 s greens, yellow and all-red unchanged), and the next decision
tries again. Each failure is counted, and the first ten are kept with time and message. If the forecast
model cannot be loaded, the controller uses the last minute instead (as on networks the model does not know)
and says so. Nothing else changes: the same seed gives the same results as before.

### 4. Every run says what its controller did
A controller may report about itself (`Controller.report()`, `None` by default). `predictive` reports:
decisions made, decisions that fell back, the first errors, which forecast it used (model version or the last
minute, and why), and time per decision (mean, 99%, longest). The command line and the API write it to
`controller.json` in the run directory, next to `spillback.json`; `compare` reports the fallbacks for every
run. It is not a contract: like `spillback.json` it is read by people and tests only.

### 5. The forecast for the open question of step 20
Step 20 left open whether the forecast model should also learn from traffic with only cars (`medium`,
`high`). No model is trained in this step; it is decided in step 26, which needs a new model for the larger
network anyway.

## How it will be checked
1. **Done when:** in Docker, the API runs `predictive` on `varied` for a full hour, and on `low`, `medium` and
   `high`, started from the browser's run form, with no fallbacks and nothing done by hand; a run can be
   paused, resumed and stopped like any other.
2. The same seed gives the same results from the API as from the command line, also with a pause.
3. A decision that raises falls back to the signal programs, the run completes, and `controller.json` lists
   the error (test with a planner that fails).
4. A forecast model that cannot be loaded gives last-minute arrivals and a note, not a failed run.
5. `POST /v1/runs` with `predictive` and a test seed is a 422; with `fixed_time` it still works.
6. CI: the catalog test and the "every controller over HTTP" test include `predictive`.
7. `compare` results are identical to step 24 (no fallbacks on the tuning seeds).

## Results (as built)

**Done when, in Docker** (`compose up --build`, API at 10 times real time, started from the Runs page in the
browser; nothing done by hand):

| Run | Decisions | Fallbacks | Time per decision: mean / 99% / longest | Teleports, collisions |
| --- | --- | --- | --- | --- |
| `varied`, seed 2001, 3600 s, paused and resumed once | 719 | 0 | 121 / 288 / 322 ms | 0, 0 |
| `low`, seed 42, 600 s | 119 | 0 | 62 / 124 / 140 ms | 0, 0 |
| `medium`, seed 42, 600 s | 119 | 0 | 67 / 96 / 106 ms | 0, 0 |
| `high`, seed 42, 600 s | 119 | 0 | 94 / 189 / 299 ms | 0, 0 |

Every run used the forecast model `arrivals-1` and wrote `controller.json`. Seed 9001 with `predictive` was
refused on the form with "seed 9001 is a test seed: predictive may not run it before the final comparison".

**Checks**
- An API run with a pause gives exactly the signals, observations and sensor reports of the command line
  (`medium`, seed 2001, 150 s; `tests/test_api_simulation.py`).
- With every decision failing from 50 s to 100 s, a `medium` run completes safely, with 10 fallbacks listed
  (`test_a_run_survives_failed_decisions`); a command outside the limits is not given; without the model
  the last minute is used and named.
- The catalog and "every controller over HTTP" tests include `predictive`; a test seed is a 422 for it and
  still works for `fixed_time`.
- `compare` on `varied`, tuning seeds, `predictive` and `fixed_time`: all 20 runs identical to step 24, no
  fallbacks (114.1 s against 168.6 s).

**Changed on the way:** a unit test expected a missing sensor report to raise; it now falls back and is
counted. The Runs page no longer says "more controllers arrive with the optimization steps".

## Known limits
- **The forecast is computed twice in an API run:** once for the Forecasts page (decision 0018) and once
  inside the controller, from the same sensor reports with the same model. Sharing it would tie the
  controller to the API; the controller's forecast is part of the times measured above.
- **Falling back hides nothing in the evaluation:** `compare` shows the number of fallbacks, and tests demand
  none.
- **Speed on larger networks** (0.7 s per decision for 12 junctions) is left to step 26.

## Left out on purpose
Showing the controller's plan live in the dashboard (it would need a contract change), and training a new
forecast model (step 26).

## Cost
Small: no new training or tuning. CI gets about 30 s more (one short `predictive` run over HTTP).
