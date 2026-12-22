# 0026 — Experiment comparison and a second driving model

Status: **accepted** 2026-12-21 (approved by the maintainer, with choice A in section 6: all three scenarios
under both driving models). No shared contract changes.
Covers step 28: "Build experiment comparison — fixed-time, reactive, predictive under matched demand and seeds.
*Done when:* comparison tables and charts generate automatically." It also builds change 11 (a second driving
model; maintainer: implement, 2026-12-21). Change 7 (sensor faults) was skipped on 2026-12-21 and is listed as
a known limitation for the README.

## Context
`compare` already runs controllers on the same cars and reports delay with 95% intervals, paired differences and
the spillback measures, but only for one scenario at a time, only on training and tuning seeds, and only as
text. The test seeds (9001-9020) have never been simulated with a controller: they are kept for this step, once
(change 3). `Runner(final_test=True)` lets `predictive` run them, and `traffic_forecasting.final_test` scores the
forecast model on them, also once. What is missing is one command that runs the final comparison, saves every run
and writes the tables and charts by itself.

## What was measured (prototype, on this machine)
**IDM (change 11).** SUMO's option `--carfollow.model IDM` replaces the driving model of every vehicle type; the
route files stay the same. Tuning seeds, all six controllers, nothing retuned or retrained (settings, queueing
model values and the forecast model all come from Krauss runs). Mean delay per vehicle:

| `varied` (5 seeds, by IDM delay) | Krauss | IDM | predictive minus it, IDM (95%) | better on |
| --- | --- | --- | --- | --- |
| `predictive` | 156.2 s | 163.8 s | | |
| `actuated` | 169.9 s | 178.8 s | -15.0 s ± 23.1 | 4/5 |
| `max_pressure` | 173.5 s | 182.0 s | -18.2 s ± 10.6 | 5/5 |
| `reactive` | 171.6 s | 192.6 s | -28.8 s ± 18.1 | 5/5 |
| `webster` | 205.6 s | 210.0 s | -46.2 s ± 23.0 | 5/5 |
| `fixed_time` | 210.0 s | 218.6 s | -54.8 s ± 16.7 | 5/5 |

- `varied`: the same order apart from `reactive` and `max_pressure` (3 and 4) swapping places.
- `grid` (2 seeds): the same order under both models (predictive 82.5 s under IDM, then actuated 90.3).
- `grid-jam` (2 seeds): `webster` first and `predictive` second under both models (290.3 against 299.3 s under
  IDM). Only `fixed_time` and `actuated` swap places (4 and 5).
- 0 collisions and 0 teleports in all 54 IDM runs. With 2 to 5 seeds this is an illustration, not a result.
- A Krauss run without the option and one with SUMO's default are the same thing, so existing results stay as
  they are.

**The report.** A prototype built Markdown tables and two SVG charts per scenario from these runs: delay per
controller under both models, and `predictive` minus each other controller, paired by seed, with 95% intervals.
One lesson: each controller's own interval is huge (`varied`, 5 seeds: ± 117 s), because the seeds differ a lot
in traffic, while the paired differences are tight (`predictive` against `actuated`: ± 5.5 s). So the delay chart
shows only the means, and the paired chart is the one that decides. matplotlib is not installed, so the charts
are SVG written by our own code (no new dependency); they follow the light or dark theme and show on GitHub.

**Size and run time.** A saved run is 1.3 to 2.5 KiB, so 720 runs are under 2 MB. Run times with 8 runs in
parallel: `varied` 30 runs in 5.5 minutes (this prototype), `grid` 60 runs in about 15 minutes (step 26, from the
file times), `grid-jam` 60 runs in 75 minutes (step 27; `predictive` takes most of it). For 20 test seeds,
6 controllers and both driving models (240 runs per scenario): `varied` about 45 minutes, `grid` about 1 hour,
`grid-jam` about 5 hours, so 6-7 hours in all, perhaps 5 with 12 runs in parallel. The forecast's final test adds
about 30 minutes.

## Decisions
1. **Driving model (change 11).** `Config.car_following` is `"Krauss"` (default) or `"IDM"`, set like the other
   overrides (`load_scenario(..., car_following="IDM")`, `--car-following` on `compare` and the new command).
   Anything else is refused. The backend adds `--carfollow.model IDM` only for IDM, so Krauss runs start SUMO
   exactly as today. `metadata.json` (not a shared contract) and `compare`'s result (format
   `traffic-ai/comparison@6`) record the model. It is not in the scenario files (format stays @4) and not on the
   Runs page or in the API: it is for evaluation only. Nothing is retuned or retrained for IDM; this tests whether
   the results hold under a different driving model, not what retuning for IDM would achieve, and the report says
   so.
2. **New command** `python -m traffic_simulation.experiment`:
   - `run --output DIR`: every scenario × driving model × controller × seed, through `compare.run_once`. Default:
     the tuning seeds, so it can be tried and tested freely. Each finished run is appended to `runs.jsonl` at
     once; started again with the same `DIR`, it continues and skips the runs already done (runs are
     deterministic, so this is not a second look at the test seeds). The slowest runs start first. At the end it
     writes `summary.json` and the report.
   - `run --final --this-is-the-final-comparison`: the 20 test seeds only, with `Runner(final_test=True)`. It
     refuses to start if the git working tree has uncommitted changes, records the commit in every file, and
     refuses a `DIR` that holds runs from another commit.
   - `report --from DIR`: rebuilds the report from `runs.jsonl` without simulating anything, so a fix in the
     tables or charts after the final run does not touch the test seeds again.
3. **Scenarios in the final run:** `varied` (corridor, 3 signals), `grid` (12 signals) and `grid-jam` (12
   signals in overload). `low`, `medium` and `high` stay regression and demo scenarios (CLAUDE.md rule). All six
   controllers, 20 test seeds, Krauss and IDM: 720 runs (section 6).
4. **The report** (`report.md` and SVG charts, written automatically). Per scenario and driving model:
   - A table: rank, mean delay with 95% interval, and `predictive` minus each other controller (paired by seed,
     95% interval, better on x/20). A verdict is worded automatically: "better" if the whole interval is below 0,
     "worse" if it is above, otherwise "no clear difference".
   - The ranking under Krauss and IDM side by side, and every change in order (change 11's *Done when*).
   - A second table: stops, longest wait, share waiting over 5 minutes, finished trips, spillbacks, green into
     full roads, blocked time, longest chain, `predictive`'s time per decision, fallbacks, collisions, teleports.
   - The two charts from the prototype.
   - Honest notes, generated: every case where `predictive` does not clearly win is listed first. A note says
     there are 30 paired comparisons (5 controllers × 3 scenarios × 2 models), so with 95% intervals one or two
     may be misleading by chance.
   - The forecast's final test (decision 5).
5. **The forecast's final test, once.** `traffic_forecasting.final_test` scores `arrivals-2` on the test seeds.
   Today it covers only `varied`, but `arrivals-2` was also trained on `grid`. It gets a `--scenarios` option and
   runs on `varied` and `grid`, plus `grid-jam` reported separately as "traffic it was not trained on". The
   report shows the model next to "same as the last minute" and "5-minute average", with the share inside the
   80% range.
6. **Results are committed** in `docs/results/` (the report, its charts, `summary.json`, `runs.jsonl`). The
   README links to them in step 30.
7. **Order of work.**
   1. Build and test everything, and make a full report on the tuning seeds.
   2. Commit and push the code (CI replay first).
   3. Run the final comparison once from that commit, in the background (several hours).
   4. Commit the results with the README and status updates as a second commit on the same branch.

   After the final run, no controller, setting or model changes. A bug in measuring or reporting is fixed and the
   report rebuilt with `report`. A bug that needs new simulations is described in the report, with both runs.

## Done when (checks)
1. Krauss runs unchanged: SUMO gets the same command line and a short `compare` run gives the same numbers as
   `main`. An IDM run differs, and an unknown model is refused.
2. The report from hand-made runs: table cells, verdict wording, ranking changes and the "does not win" list are
   tested on numbers worked out by hand; both charts are valid SVG with one mark per controller.
3. `experiment run` on tuning seeds (short duration) writes `runs.jsonl`, `summary.json`, `report.md` and the
   charts. Interrupted and started again, it does not repeat finished runs.
4. Refusals: development mode refuses test seeds; `--final` refuses tuning seeds, a missing confirmation, a dirty
   working tree and a directory from another commit.
5. The final run: 720 runs, every controller gets the same vehicles per seed, teleports and collisions in every
   table, the report written automatically; the forecast's final test run once.
6. CI replay (Docker and Node jobs) passes.

## 6. Choice for the maintainer
- **A (recommended): all three scenarios under both driving models.** 720 runs, about 5-7 hours (overnight in the
  background). The IDM check then covers the spillback case too, where `predictive` does not win.
- **B: IDM on `varied` and `grid` only.** `grid-jam` under Krauss only: 600 runs, about 4 hours. The ranking under
  overload is then not checked under a second driving model.

## Known limits
- Every controller was tuned under Krauss, and the forecast model and queueing values were fitted on Krauss
  runs; IDM tests whether results hold under a different driving model without retuning.
- Sensors work perfectly (change 7 skipped).
- `actuated` decides every second, the others every 5 s (as in every comparison since step 22).
- Mean delay includes unfinished cars and the time spent waiting to enter, as in `compare`.
- No dashboard page for the results in this step. The browser demo mode (step 29) can load `summary.json`.

## As built (code, before the final run)
- `traffic_simulation/experiment.py` (runs, resuming, the final-run guards, the command line) and
  `traffic_simulation/report.py` (verdicts, rank changes, the "does not clearly win" list, Markdown and SVG
  charts). Two modules instead of one: the report part never simulates.
- `Config.car_following`; the backend adds `--carfollow.model IDM` only for IDM and writes `car_following` to
  `metadata.json`; `compare --car-following`, `compare.run_once(..., final_test=)`, and every run records
  `car_following` and `predictive`'s `decision_ms` (format `traffic-ai/comparison@6`).
- `traffic_forecasting.final_test --scenarios`: runs go to `runs/<scenario>/`, `scores` covers the scenarios the
  model was trained on and `not_trained_on` the others; at least one trained scenario is required.
- The final run refuses: no confirmation, `--seeds` or `--duration`, a narrowed plan (fewer scenarios, driving
  models or controllers), an uncommitted working tree, and a directory holding another experiment (another
  commit, other seeds). It writes under `artifacts/` (ignored by git), so a restart finds the tree unchanged.

**Checks.**
1. Krauss unchanged: SUMO's command line is the same apart from the run directory and port (test), and the dry
   run's 54 Krauss runs (3 scenarios, 6 controllers, tuning seeds 2001-2003, full length) equal the step 26
   (`varied`, `grid`) and step 27 (`grid-jam`) comparisons in every figure those have. An IDM run gets the
   same cars and a different delay; an unknown model is refused.
2. Report from hand-made runs: paired differences, verdicts, rank changes, the "does not clearly win" list,
   table cells and the forecast table worked out by hand; charts parse as SVG with one mark per controller
   and driving model, an interval line per difference and a legend entry per model.
3. Resume: a run broken off after 3 of 8 runs, with a cut-off last line, continues and simulates each run once.
4. Refusals tested as listed above; `predictive` runs a stand-in test seed only in the final mode.
5. Dry run of the whole plan on 3 tuning seeds at full length: 108 runs in 49 minutes with 12 in parallel, 0
   failures; the report and six charts were written automatically and look right in light and dark mode. The
   ranking was the same under both driving models in all three scenarios.
6. Host tests: 381 passed, 53 skipped (database tests without a database); one KPI test failed once on a
   Windows file lock while the dry run loaded the machine and passed on its own.
7. CI replay: Docker job 524 passed, no skips, smoke and HTTP steps OK (the first image build hit a PyPI
   download timeout; the retry passed); Node job 36 passed, typecheck and build OK.

## Results (final run)
The full report, charts and every run are in `docs/results/step-28/` (`report.md`; `runs.jsonl` holds the
720 runs, `summary.json` the analysis, `experiment.json` the plan and commit, `forecast_final_test.json` the
forecast's final test).

**How the run went.** Commit `6b94f13`, started 2026-12-21 18:53 with 12 in parallel. After 54 runs (the 40
`predictive` runs on `grid-jam` and 14 on `grid`) one run failed in TraCI ("unpack requires a buffer of 3
bytes", 22:54) and the experiment stopped; which run it was is not known, as its temporary directory was
gone. The forecast's final test ran right after it, once, as planned. The experiment was then resumed from
the same commit and plan, keeping the 54 saved runs, through a script outside the repository that only logs
a failing run (none failed again). The computer slept from 01:29 to 14:39 during the resume, which paused
it; it finished on 2026-12-22 at 15:50. Runs are deterministic and no controller reads the clock, so the
results equal one uninterrupted run. Only the measured time per decision is affected: eight `varied`/Krauss
runs each contain a "decision" of about 10 hours (the sleep), and the runs after waking were slowed down. So
after the final run, and changing only how that figure is summarised, the report gives the median run and
says how many runs contain a pause of over 60 s (`report.decision_time`, tested); it was rebuilt with
`experiment report --from`, without simulating again.

**Checks on the data.** 720 runs, each once; on every seed every controller got the same vehicles under each
driving model. `predictive` had no fallbacks. Teleports 1 and vehicles in collisions 2, all in one
`max_pressure` run on `grid-jam` under Krauss; none for the other controllers.

**`predictive` minus each other controller** (paired by seed, 95% interval, seeds on which `predictive` was
better; "better" or "worse" only when the whole interval is on one side of 0):

| Scenario | Model | Rank | vs `actuated` | vs `reactive` | vs `max_pressure` | vs `webster` | vs `fixed_time` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `varied` | Krauss | 2 | +1.0 s ± 3.8 (9/20) | -13.5 ± 4.6 (19/20) | -17.6 ± 4.2 (19/20) | -49.1 ± 9.7 (20/20) | -49.2 ± 8.1 (20/20) |
| `varied` | IDM | 1 | -3.3 ± 5.1 (14/20) | -17.1 ± 4.4 (19/20) | -21.6 ± 3.5 (20/20) | -52.5 ± 12.0 (20/20) | -46.9 ± 7.2 (20/20) |
| `grid` | Krauss | 1 | -10.4 ± 0.9 (20/20) | -14.3 ± 1.0 (20/20) | -62.3 ± 5.4 (20/20) | -28.4 ± 5.0 (20/20) | -29.4 ± 0.9 (20/20) |
| `grid` | IDM | 1 | -8.3 ± 0.7 (20/20) | -10.8 ± 0.9 (20/20) | -63.1 ± 5.6 (20/20) | -25.1 ± 4.4 (20/20) | -26.9 ± 0.8 (20/20) |
| `grid-jam` | Krauss | 2 | -32.8 ± 34.3 (13/20) | -4.6 ± 7.5 (11/20) | -409.6 ± 20.9 (20/20) | **+10.9 ± 4.4 (1/20)** | -68.8 ± 9.6 (20/20) |
| `grid-jam` | IDM | 2 | -40.3 ± 36.9 (14/20) | -22.4 ± 21.1 (16/20) | -405.8 ± 21.2 (20/20) | **+12.0 ± 3.6 (0/20)** | -72.6 ± 10.6 (20/20) |

What this says, honestly:
- **`grid` (12 signals, turn lanes):** `predictive` is best under both models, against every controller, on
  every seed. The step 26 result on the tuning seeds (-10.2 s ± 1.5 against `actuated`) holds: -10.4 ± 0.9.
- **`varied` (corridor of 3):** `predictive` and `actuated` are level: +1.0 s ± 3.8 under Krauss (`actuated`
  ranks first) and -3.3 ± 5.1 under IDM. The tuning seeds had suggested a lead (-7.6 s ± 6.0, 8 of 10); on the
  test seeds it is not there. It clearly beats the other four.
- **`grid-jam` (overloaded grid):** `webster` beats it under both models, by 11-12 s on 19-20 of 20 seeds (on
  the tuning seeds +5.2 s ± 9.4, not certain then). Against `actuated` and `reactive` it is ahead on average
  but certain only under IDM; those two let jams spread (full-road green 1,700-3,700 lane-seconds per hour,
  chains of 10-12 roads), `predictive` keeps them local (80 s, chain 2-3).
- **Driving model (change 11):** nothing was retuned for IDM. The order is the same in `grid` and `grid-jam`;
  in `varied` `predictive` and `actuated` swap (they are level under both) and so do `webster` and
  `fixed_time` (5 and 6).

**Forecast (`arrivals-2`, final test, 60 s, vehicles):** `grid` 0.98 (tuning seeds 1.01; 5-min average
1.27, last minute 1.63), `varied` 1.72 (tuning 1.72; 2.11, 2.59), `grid-jam`, not trained on, 1.62 (tuning
1.61; 2.10, 2.80); 87%, 80% and 80% of true counts inside the 80% range. The test seeds confirm the tuning
figures.

**Time per decision** (median run, 12 runs sharing the machine, so slower than alone): `varied` 0.39-0.50 s,
`grid` 1.5-1.6 s, `grid-jam` 1.3 s; alone on the host a `grid` decision takes about 0.34 s (step 26).

## Cost
Code: `experiment.py` and `report.py` in `services/simulation`, the driving-model option, the forecast
`--scenarios` option, tests and docs. Run time: about 5-7 hours (A) or 4 hours (B) for the
final run, once, plus the development runs.
