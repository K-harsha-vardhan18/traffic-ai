# 0018 — Live forecasts

Status: **accepted** 2026-12-15 (approved by the maintainer: "Approve, build it"), including the
**new shared contract** `ForecastReport` 1.0.0. Covers step 20: "Serve live forecasts. *Done when:*
dashboard shows predicted vs actual arrivals." Implemented on branch `feature/live-forecasts`; see
"Implementation notes" at the end.

## Context
Step 19 made the model `arrivals-1`. `TrafficForecast` 2.0.0 and the table `traffic_forecasts` exist, but
nothing writes them yet. `FeatureBuilder` was written to be fed live. The dashboard needs forecasts
together with what really happened, and no contract carries both.

## Proposal

### 1. Forecasting during a run
A new class `LiveForecaster` (`traffic_forecasting/live.py`) runs in the API process, next to the KPI
collector. Every 5 simulated seconds it receives the same sensor reports and signals that go to
`detectors.jsonl` and `signals.jsonl`, and makes a forecast for every lane and for 15, 30, 45 and 60 s.
The first one comes after 60 s.

- It works in memory, never through the database, so the predictive controller of step 25 can use the
  same class.
- It only reads. Vehicles, signals and KPIs of a run stay exactly the same.
- If forecasting fails, the run continues, and the dashboard shows the reason.
- The API gets `traffic-forecasting[model]` as a dependency. The Docker image already contains it.

### 2. Where forecasts go

| Where | What |
| --- | --- |
| `forecasts.jsonl` in the run directory | every `TrafficForecast` 2.0.0 message |
| PostgreSQL `traffic_forecasts` | the same messages, stored by the existing follower; no migration needed |
| `forecast_report.json` in the run directory | the final `ForecastReport`, written before `summary.json` |
| `GET /v1/runs/{run_id}/forecasts` | the `ForecastReport`: from memory while the run is live, then from the file |

The endpoint takes an optional `horizon_s` (15, 30, 45 or 60) and then returns only that horizon. It
answers 404 for an unknown run, 422 for another horizon, and 409 with a reason if there are no forecasts.

### 3. New contract `ForecastReport` 1.0.0

| Field | Meaning |
| --- | --- |
| `schema_version`, `run_id`, `model_version` | |
| `simulation_time_s` | simulated time the report covers up to |
| `range_percent` | intended share inside the range: 80 |
| `traffic` | `unseen`: the kind of traffic the model learned from, with another seed. `training`: a run the model was trained on. `other`: a scenario it was not trained on |
| `issued_at_s[]` | when the forecasts were made |
| `horizons[]` | one entry per horizon, see below |

Each horizon has:
- `horizon_s`;
- `lanes[]`: `lane_id`, `intersection_id`, and the lists `expected[]`, `low[]`, `high[]` and `actual[]`, with one
  value per entry of `issued_at_s`. `actual` is the number the `advance` sensor counted, and `null` until the
  horizon has passed;
- `scores`: number of checked forecasts, average arrivals, mean absolute error of the model and of the two
  simple forecasts (last period, average of the last 5 min), bias, and share inside the range. They are
  `null` until a forecast can be checked.

Rules checked by producers and tests: lists have equal lengths; `low <= expected <= high`; `actual` is known
exactly when `issued_at + horizon <= simulation_time`. Values are rounded to two decimals; the exact ones
are in `forecasts.jsonl`. **Producer:** forecasting, through the API. **Consumer:** dashboard.

### 4. Dashboard: a Forecasts page
- Choose an intersection and how far ahead (60 s at first).
- One chart per approach: the expected number, its range as a band, and the real number. All are drawn at the
  time the forecast was **for**, so the lines can be compared directly. The last 15 min or the whole run.
- Figures above the charts: the model's error, the error of both simple forecasts, and the share inside the range.
- The page refreshes every 5 s, like Analytics. Without a run it shows a recorded sample, labelled as such.
- A note when the scenario differs from the training data, or when the model was trained on that very run.

### 5. Runs without forecasts
- **Test seeds (9001-9020):** the page would show the model's score on them, before the final test of
  step 28. Such runs work as before, but without forecasts, and the page says why.
- **Another road network, or a step length with sensor reports other than every 5 s:** the model does not fit.

## Measurements
Prototype, not in the repository.

- **Same result live:** feeding a recorded run one interval at a time gives exactly the forecasts of step 19.
- **Time:** about 10 ms per forecast for all 12 lanes, at most 29 ms, or 7.5 s per simulated hour. At the normal
  speed (10x) there are 500 ms between forecasts.
- **Size per simulated hour:** 34,032 messages, 13 MB, about as much as `observations.jsonl`. A report for one
  horizon is 184 KB, or 44 KB compressed.

**Accuracy depends on the scenario.** Errors in vehicles within 60 s, fixed signals; three seeds of one hour
each, and the ten tuning seeds for `varied`:

| Scenario | Average arrivals | Error: last 5 min | **Error: model** | Bias | Inside the range |
| --- | --- | --- | --- | --- | --- |
| `varied` | 5.1 | 2.0 | **1.6** | 0.0 | 82% |
| `low` | 3.9 | 1.7 | **1.4** | +0.1 | 83% |
| `medium` | 7.7 | 2.3 | **2.1** | -1.7 | 68% |
| `high` | 7.6 | 2.5 | **2.1** | -1.8 | 67% |

On `medium` and `high` the model beats the simple forecasts by less, predicts too few vehicles, and its range
is too narrow. There are two reasons:
- **Only cars.** The model learned from traffic with trucks, buses and cautious drivers, which leaves a green
  light more slowly. This is the main reason between junctions: there the bias is -2.4 with cars only and
  -0.5 with the same demand and the normal vehicle mix.
- **Heavier traffic** than it was trained on. This adds a bias of about -0.8 on entry roads.

**I propose showing this, not hiding it:** forecasts run for these scenarios too, with a note on the page.
`low`, `medium` and `high` are demo scenarios and are not used for the final comparison. Whether the model should
also learn from them is better decided when it is retrained, probably in step 25 or 26.

## Known limits
- **The real number comes from the sensor,** as in training, not from the simulator's exact state.
- **Scores of a single run vary.** A run's score is an illustration; the model's quality is in `model.json`.
- **Live forecasts exist only for runs started in the API,** not for command-line runs.

## Left out on purpose
Forecasts in the live WebSocket messages (that would change `SimulationUpdate`, and one update every 5 s is
enough), use by a controller (steps 23 and 25), a new training, and forecasts for other networks (step 26).

## Alternatives considered
- **The dashboard compares `TrafficForecast` messages with sensor counts itself:** several MB per refresh, and
  the scores would be computed in two places.
- **A separate forecasting process:** it would be independent of the API, but the controller needs the forecast
  in memory before its next decision.

## How it will be checked
1. Live forecasts equal those computed afterwards from the run's files, for a real SUMO run.
2. A run gives identical vehicles, signals and KPIs with and without forecasting.
3. No future data: changing later sensor reports does not change earlier forecasts.
4. `actual` and the scores are recomputed from `detectors.jsonl` by separate code.
5. Test seeds, another network and another reporting interval give no forecasts, and the reason is shown.
6. A failing model does not stop the run.
7. Every message and report passes its contract; PostgreSQL holds the same messages as `forecasts.jsonl`.
8. Pause, resume and stop: no forecast is missing or repeated.
9. In the browser, with a live `varied` run: predicted and real arrivals appear and grow, for every
   intersection and horizon.

## Implementation notes
- **Code:** `traffic_forecasting/live.py`; `apps/api` (`runs.py`, `main.py`); `ingest_forecasts`,
  `query_forecasts` and `follow.py` in ingestion; `pages/Forecasts.tsx`, `components/ForecastChart.tsx` and
  `data/forecasts.ts` in the dashboard. `SensorSystem` now also exposes the signal per lane (`signals`);
  controllers still do not get it.
- **`metadata.json` of API runs** has a new entry `forecasts` with the model version, or the reason why the run
  has no forecasts. Without it the reason would be lost when the API restarts.
- **If forecasting fails in the middle of a run,** forecasts made before stay in `forecasts.jsonl` and
  PostgreSQL, but there is no report, and the page shows the reason.
- **Every run loads its own copy of the model** and drops it when it ends.
- **Same forecasts live and afterwards:** for a real 300 s SUMO run over HTTP, all 2,352 live forecasts equal
  those computed from its recorded files, and every real number equals the sum of the counts in
  `detectors.jsonl`. Observations, sensor data, signals, KPIs, spillback and summary are identical to
  those of a command-line run, which makes no forecasts.
- **Browser check (plan "Done when"):** a live `varied` run showed different predicted and real arrivals for
  all 4 horizons and 12 approaches, growing every 5 s; a live `medium` run showed the note; a finished run
  was read from its file; a run with test seed 9001 showed the reason instead.
- **At 10x speed the page is up to 50 simulated seconds behind the header,** because it refreshes every 5 real
  seconds.
