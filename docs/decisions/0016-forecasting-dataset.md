# 0016 — Forecasting dataset

Status: **accepted** 2026-12-14 (approved by the maintainer: "Approve, build it"), including the
**new shared contract** `SignalObservation` 1.0.0. Covers step 18 and the part of change 3 (decided:
implement) that belongs to it. Implemented on branch `feature/forecast-features`; see
"Implementation notes" at the end.

## Context
Step 18 turns sensor data into a training dataset for the arrival forecast. Three things are missing:
- `detectors.jsonl` has no signal state, and the only files that do also contain exact data.
- Nothing stops code from training on test seeds.
- All runs use fixed signals with 30 s of green. Our own controller will change those times, and the
  forecast has to keep working when it does.

## Proposal

### 1. What is forecast
For every incoming lane, every 5 s: **how many vehicles will pass the `advance` sensor** in each of
the next four 15 s blocks (0–15, 15–30, 30–45, 45–60 s).

- Vehicles need about 20 s more from that sensor to the stop line, so the forecast covers about
  80 s ahead at the stop line. One signal cycle is 70 s today.
- Blocks tell the optimizer *when* vehicles arrive. Adding them up is as accurate as forecasting
  60 s directly (error 1.61 and 1.62 vehicles).

### 2. What the forecast may use
40 features per lane, all from sensors, signals and fixed road facts:

| Group | Features |
| --- | --- |
| Arrivals on this lane | the last eight 15 s counts; totals over 1, 3 and 5 min; occupancy and speed |
| This lane | departures, estimated vehicles and queue, queue growth over 30 and 60 s |
| Signal | green or not, and for how long |
| Roads feeding this lane | the same kind of values, for straight-on and turning traffic separately |
| Whole network | vehicles that entered in the last 1 and 5 min |
| Road | length; network entry or not |

- **No time since the start of the run.** In `varied` the peak always falls in the middle of the
  run, so the model could learn our generator instead of traffic. Leaving it out costs nothing
  (error 1.691 without it, 1.689 with it).
- Forecasts start after 60 s. Until 5 min have passed, totals are scaled up from the time available.

### 3. No future leakage, by construction
One class, `FeatureBuilder`, receives the reports one interval at a time, as a live system would,
and returns the features for that moment. It never has later data. Targets are added afterwards by
separate code. Step 20 uses the same class live, so training and live features cannot differ.

### 4. New contract `SignalObservation` 1.0.0
Every run also writes `signals.jsonl`: one row per incoming lane, at the same times as
`detectors.jsonl`.

| Field | Type |
| --- | --- |
| `schema_version` | const `1.0.0` |
| `run_id` | UUID |
| `lane_id`, `intersection_id` | string |
| `simulation_time_s` | number > 0 |
| `signal` | `green`, `yellow` or `red` |
| `time_in_signal_s` | number ≥ 0, since the signal last changed |

`signal` is green if any movement from the lane has green. The planned next switch is left out,
because a controller can still change it. **Producer:** simulation (CLI and API runs).
**Consumer:** forecasting. No existing contract, table, route or live message changes.

`metadata.json` (not a shared contract) also gains the fixed road facts: lane lengths and which
lanes feed which.

### 5. Two kinds of training runs
Each training and tuning seed is run twice: with the fixed signals, and with a **random green time**
of 10–60 s for every green phase, drawn from the seed. The random controller is only for collecting
data and does not appear in the browser.

One command simulates all 80 one-hour runs (30 training and 10 tuning seeds, twice) and keeps only
what forecasting may read. That took about 10 min with 8 processes in the prototype. A second
command builds the dataset.

### 6. The dataset
`dataset.npz` (about 670,000 rows) plus `dataset.json`, which lists the seeds, run ids, controllers,
feature names, software versions and a hash of the data. Both stay in `artifacts/` and are not
committed; the same commands must give the same hash.

### 7. Change 3: test seeds are refused
- The collection command and the dataset builder accept only training and tuning seeds. Test seeds,
  and seeds outside the split such as 42, raise an error.
- The seed comes from each run's own `metadata.json`, not from a folder name.
- Every row and `dataset.json` record the seed and its split.
- Scoring on test seeds gets its own, separately named function in step 19.

## Measurements
Prototype, not in the repository; real SUMO, one-hour `varied` runs. Trained on the 30 training
seeds and scored on the 10 tuning seeds; no test seed was used. The model is XGBoost with settings
that were not tuned. Figures are mean absolute errors, in vehicles.

**Is there something to learn?** Arrivals in the next 60 s (5.15 on average):

| Forecast | Fixed signals | Random greens |
| --- | --- | --- |
| Same as the last 60 s | 2.41 | 2.77 |
| Average of the last 5 min | 2.02 | 2.23 |
| **XGBoost, proposed features** | **1.61** | **1.75** |

**Why random greens?** Next 30 s, lanes between two junctions only:

| Trained on | Scored on fixed signals | Scored on random greens |
| --- | --- | --- |
| Fixed signals only | 1.01 | 1.54 |
| **Both (proposed)** | **1.03** | **1.26** |

**Which features matter?** Without the feeding roads, the 60 s error between junctions rises from
1.71 to 2.29. Without the queue estimates it rises to 1.94.

**Leak check.** On entry roads the model beat a reference that knows the true arrival rate, which
should be impossible for random arrivals. The gain comes only from lanes with long queues, where
vehicles arrive at the pace of the queue. In free flow the model is slightly worse than the reference
(1.04 against 1.00 at 30 s), so there is no sign of a leak.

## Known limits
- **Little to gain on quiet entry roads:** arrivals there are random, and the model is already close
  to the best possible. Most of the gain is between junctions and in congestion.
- **Vehicles waiting outside the network are invisible** to the sensors, so when a queue reaches
  the start of an entry road, the forecast shows what can enter, not what wants to.
- **Random greens are not our future controller.** Its choices depend on traffic, so the forecast
  must be checked again on its runs (step 25).
- **One network.** The features do not depend on its size, but using them on 10 or more junctions
  (step 26) is untested.

## Left out on purpose
- Training and saving a model (step 19).
- Changing `TrafficForecast`. It carries a queue length, not arrivals, and will need its own proposal
  in step 19.
- Forecast ranges (change 5, undecided, due before step 19).

## How it will be checked
1. Cutting off or scrambling everything after a moment leaves that moment's features unchanged.
2. Targets are compared with counts taken directly from `detectors.jsonl`, and features with a small
   example worked out by hand.
3. Building twice from the same runs, and simulating a seed again, gives the same hash.
4. Test seeds and unknown seeds are refused, including a run in a misleadingly named folder.
5. The builder still works when `observations.jsonl` and `demand.json` do not exist.
6. `signals.jsonl` matches SUMO's signal states in CLI and API runs and validates against the contract.
7. Queue estimates rebuilt from the two files equal the ones controllers received.
8. Results of `low`, `medium`, `high` and `varied` stay the same.
9. The tables above are repeated with the final code.

## Implementation notes
- **Code:** `traffic_simulation/collect.py` (collection, `random_green`), `sensors.py` (signal rows),
  `seeds.py` (`require_development`), `traffic_forecasting/features.py` and `dataset.py`. Tests:
  `services/simulation/tests/test_collect.py`, `services/forecasting/tests/`.
- **Forecasting depends on the simulation package**, for the seed split, the queue estimator and the
  contract checks, so each exists only once. XGBoost became an optional extra until step 19.
- **Random greens are whole seconds.** Runs get an id derived from their settings, so simulating a
  seed again gives byte-identical files.
- **Same data on Windows and Linux:** four 300 s runs simulated and built in Docker give the same hash as
  on Windows.
- **Dataset:** 669,120 rows from 80 runs, 19 MB. Collecting took 11 min with 8 processes while tests
  ran alongside, building 1 min. No run had a teleport or collision.
- **Independent check:** targets of four fixed-signal runs equal those computed by the prototype from
  its own recordings (133,632 values, no difference), and so do the 16 features compared, except in the
  first two minutes, where unknown history is handled differently.
- **Old results are unchanged:** `low`, `medium`, `high` (seed 42) and `varied` (seed 1001) give the
  same observations, sensor data, KPIs, spillback and summaries as before.

**Final figures** (final code, same seeds and model settings as above; errors in vehicles):

| Arrivals in the next 60 s | Fixed signals | Random greens |
| --- | --- | --- |
| Same as the last 60 s | 2.41 | 2.80 |
| Average of the last 5 min | 2.02 | 2.22 |
| **XGBoost** | **1.61** | **1.76** |
| XGBoost, entry roads only | 1.66 | 1.70 |
| XGBoost, between junctions only | 1.50 | 1.86 |

| Next 30 s, between junctions, trained on | Fixed signals | Random greens |
| --- | --- | --- |
| Fixed signals only | 1.00 | 1.55 |
| **Both** | **1.02** | **1.25** |

Without the feeding roads, the 60 s error between junctions rises from 1.69 to 2.30; without the queue
estimates, to 1.96. These models only test the dataset; the real one is trained in step 19.
