# 0017 — Arrival model

Status: **accepted** 2026-12-14 (approved by the maintainer: "Approve, build it"), including the
**changed shared contract** `TrafficForecast` 2.0.0 and migration 0005. Covers step 19, change 5
(decided: implement) and the part of change 3 that belongs to this step. Implemented on branch
`feature/arrival-model`; see "Implementation notes" at the end.

## Context
Step 18 made the dataset. This step trains the forecast that steps 20 and 23 will use.
`TrafficForecast` 1.0.0 holds a predicted queue length, but the model forecasts arrivals, and change 5
adds a range. No code writes or reads that contract yet.

## Proposal

### 1. What the model says
Per lane, for each of the next 15, 30, 45 and 60 s: **how many vehicles will have arrived by then**
(at the `advance` sensor), as three numbers:
- **expected**: the average to be expected;
- **low** and **high**: the true number should be below `low` in 10% of cases and above `high` in 10%,
  so 80% or more fall inside.

Totals "by then" suit the optimizer, which needs the number of vehicles that can be waiting at a
given moment. Ranges of single blocks could not be added up. The numbers keep their decimals;
rounding them made the range wider than intended (88% inside instead of 81%).

### 2. The models
XGBoost, trained only on the 30 training seeds: four models for the expected arrivals per 15 s block,
which are added up, and four for the ranges. `low <= expected <= high` is enforced, and no value
falls as the time grows.

Settings were compared by cross-validation **inside the training seeds**: each fold leaves out six
whole seeds. All nine combinations tried, with up to 1500 rounds, were within about 2.5% of each
other, so size decides: depth 5, 300 rounds, learning rate 0.05. A larger model (depth 6, 400 rounds)
had a 1% lower error at 2.5 times the size.

### 3. Contract `TrafficForecast` 2.0.0
Still one message per lane, issue time and horizon:

| Field | Change |
| --- | --- |
| `schema_version` | `2.0.0` |
| `run_id`, `forecast_id`, `intersection_id`, `lane_id`, `issued_at_simulation_time_s`, `model_version` | unchanged |
| `horizon_s` | unchanged; arrivals are counted from the issue time until then |
| `predicted_queue_length_vehicles` | **removed** |
| `expected_vehicles`, `low_vehicles`, `high_vehicles` | **new**, numbers ≥ 0 |
| `range_percent` | **new**, the intended share inside the range: 80 |

Domain rule: `low_vehicles <= expected_vehicles <= high_vehicles`. Version 1.0.0 is no longer
accepted; nothing ever produced it. **Producer:** forecasting (live from step 20). **Consumers:**
optimization, API and dashboard, later.

**Migration 0005** changes the empty `traffic_forecasts` table the same way. If the table has rows
after all, the migration fails instead of deleting them.

### 4. The saved model is committed
`services/forecasting/src/traffic_forecasting/models/arrivals-1/` holds the eight model files and
`model.json`: the training seeds, dataset hash, settings, feature names, software versions, a hash of
every model file, and the scores. It takes 2.7 MB in Git (9.7 MB on disk), so step 20, Docker and a fresh checkout
work without 15 minutes of simulation and training. A later model gets a new version next to it.

### 5. Change 3: seeds
- Training accepts **only training seeds**. Tuning, test and unknown seeds raise an error.
- `model.json` lists the seeds; a model that lists others cannot be loaded.
- **Test seeds** get their own command, `python -m traffic_forecasting.final_test`. It simulates and
  scores them for a saved model and writes a separate report.
- **I propose not running it yet.** Steps 25 and 26 will probably require retraining. If we looked at
  the test score now and then changed the model, the test seeds would no longer be unseen. It runs
  once, for the final model, in step 28. Until then, results are for the tuning seeds.

### 6. What is reported
For every horizon: the mean absolute error and bias, next to the two simple forecasts (same as the last
period; average of the last 5 min), and the share of arrivals below, inside and above the range.
Reported separately for fixed signals and random greens, entry roads and roads between junctions, and
long queues. Predictions for the tuning seeds are saved in `artifacts/`, not committed.

## Measurements
Prototype, not in the repository; proposed settings, trained on the training seeds and scored on the
ten tuning seeds. No test seed was used. Errors are in vehicles.

| Arrivals within | 15 s | 30 s | 45 s | 60 s |
| --- | --- | --- | --- | --- |
| Average number | 1.27 | 2.54 | 3.82 | 5.09 |
| Error: same as the last period | 1.24 | 2.03 | 2.41 | 2.61 |
| Error: average of the last 5 min | 1.00 | 1.49 | 1.85 | 2.12 |
| **Error: model** | **0.76** | **1.11** | **1.40** | **1.68** |
| Inside the range (intended: 80% or more) | 87% | 82% | 80% | 81% |
| Below / above the range (intended: 10% each) | 3 / 10% | 8 / 10% | 9 / 10% | 9 / 10% |
| Width of the range | 2.5 | 3.9 | 4.7 | 5.6 |

Within 60 s:

| | Average of the last 5 min | **Model** | Inside the range |
| --- | --- | --- | --- |
| Fixed signals | 2.02 | **1.61** | 82% |
| Random greens | 2.22 | **1.76** | 80% |
| Entry roads | 1.90 | **1.68** | 81% |
| Between junctions | 2.57 | **1.68** | 81% |
| Estimated queue of 16 or more | 2.60 | **1.62** | 80% |

The range holds equally well in all of these groups. A forecast for all 12 lanes took 14 ms with a
larger model; decisions are made every 5 s.

## Known limits
- **The tuning seeds are not entirely untouched:** the features and random greens of decision 0016, and
  the model's size, were judged on them. Scores on them may look slightly too good. Only the test seeds
  are untouched, hence the rule above.
- **Short horizons are rarely below the range:** within 15 s the low value is often 0, and fewer than 0
  vehicles cannot arrive.
- **The model fits this network and these demand ranges.** Other networks need new training data.
- **Retraining elsewhere may give slightly different files.** The same computer and thread count gave
  identical files; another thread count did not. The committed files are the reference.
- **Whether the range improves the signals is open.** Step 23 compares both.

## Left out on purpose
Live forecasts and their storage (step 20), forecasts beyond 60 s, separate models per lane, and other
model types.

## How it will be checked
1. Training refuses tuning, test and unknown seeds; a model listing such seeds cannot be loaded.
2. Changing tuning data does not change the trained model.
3. Training twice gives identical files.
4. The saved model reproduces its saved predictions, also in Docker; damaged files are refused.
5. `low <= expected <= high`, and values never fall as the horizon grows, for every prediction.
6. The scores are recomputed from the saved predictions by separate code.
7. The final-test command is tested with substitute seeds only.
8. Contract tests, and the migration on an empty table and on one with a row.
9. The tables above are repeated with the final code.

## Implementation notes
- **Code:** `traffic_forecasting/model.py`, `scores.py`, `train.py`, `final_test.py`; guards
  `require_training` and `require_test` in `traffic_simulation/seeds.py`; migration
  `0005_arrival_forecasts.sql`. Tests: `services/forecasting/tests/test_forecasting_model.py`.
- **The final figures equal those above:** the final code gives the same tables. For the 60 s horizon,
  separate code that reads the true arrivals directly from `detectors.jsonl` found the same error
  (1.684) and share inside the range (81.2%) over all 167,280 tuning rows.
- **Bias:** the model predicts slightly too few vehicles, by 0.05 of 5.09 within 60 s.
- **Every tuning seed improves:** the 60 s error is 16 to 23% below that of the 5 min average, and
  79 to 83% of true numbers are inside the range.
- **Training** took 2 min and gave byte-identical files twice on the same computer. Loading takes 0.1 s,
  a forecast for 12 lanes 12 ms.
- **The test seeds have not been simulated or scored.** The final-test command needs the option
  `--this-is-the-final-model`; its test uses the substitute seeds 7001 and 7002.
- **Docker images grew:** XGBoost brings a 207 MB GPU package on Linux that is not used here. It is pinned
  in `constraints.txt`. The committed model gives the same predictions in Docker as on Windows.
- The contract tests used `2.0.0` as their example of an invalid version; it is now `99.0.0`.
