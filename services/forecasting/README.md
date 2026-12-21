# Forecasting

Owner: Forecasting. Forecasts how many vehicles will arrive on every incoming lane in the next four
15 s blocks: the features and training dataset (step 18, decision 0016) and the model (step 19,
decision 0017). Runs started through the API forecast live (step 20, decision 0018). Since step 26 the model
knows two networks, the corridor (`varied`) and the 12-signal grid (`grid`, decision 0024).

```powershell
.venv\Scripts\python.exe -m pip install -c constraints.txt -e services/simulation -e "services/forecasting[model]"
# 1. Simulate the training and tuning seeds of both networks (about 1 hour, 3 GB):
.venv\Scripts\python.exe -m traffic_simulation.collect --scenario varied --output artifacts/forecast-runs/varied --workers 5
.venv\Scripts\python.exe -m traffic_simulation.collect --scenario grid --output artifacts/forecast-runs/grid --workers 10
# 2. Build the dataset (about 7 min, 6 million rows):
.venv\Scripts\python.exe -m traffic_forecasting --runs artifacts/forecast-runs/varied artifacts/forecast-runs/grid --output artifacts/forecast-dataset
```

The second command prints a hash of the data. The same runs always give the same hash.

```powershell
# 3. Train the model and score it on the tuning seeds (about 13 min):
.venv\Scripts\python.exe -m traffic_forecasting.train --dataset artifacts/forecast-dataset --output artifacts/forecast-model
```

You don't need any of this to use the model: `arrivals-2` is in `src/traffic_forecasting/models/`. It replaced
`arrivals-1` (corridor only, decision 0017), which is in git history.

```python
from traffic_forecasting.model import load
prediction = load().predict(features)      # FeatureBuilder.features(): one row per lane
prediction.expected, prediction.low, prediction.high       # vehicles until 15, 30, 45 and 60 s
```

Scores on the ten tuning seeds, which the model was not trained on (errors in vehicles):

| `varied` (corridor), arrivals within | 15 s | 30 s | 45 s | 60 s |
| --- | --- | --- | --- | --- |
| Average number | 1.27 | 2.54 | 3.82 | 5.09 |
| Error: same as the last period | 1.24 | 2.03 | 2.41 | 2.61 |
| Error: average of the last 5 min | 1.00 | 1.49 | 1.85 | 2.12 |
| Error: model (`arrivals-1`, corridor only) | 0.76 | 1.11 | 1.40 | 1.68 |
| **Error: model** | **0.78** | **1.15** | **1.44** | **1.72** |
| True number inside the range (intended: 80% or more) | 86% | 81% | 80% | 81% |

| `grid`, arrivals within | 15 s | 30 s | 45 s | 60 s |
| --- | --- | --- | --- | --- |
| Average number | 0.47 | 0.94 | 1.42 | 1.89 |
| Error: same as the last period | 0.59 | 1.11 | 1.49 | 1.68 |
| Error: average of the last 5 min | 0.54 | 0.87 | 1.11 | 1.30 |
| **Error: model** | **0.39** | **0.64** | **0.85** | **1.01** |
| True number inside the range | 92% | 90% | 88% | 87% |

Both networks count alike in training: the grid has 8 times as many lanes, and without weights the corridor's
error grew to 1.75 (decision 0024). The model learns from mixed traffic only, as in the evaluation scenarios;
on the car-only demos `medium` and `high` it expects too few vehicles (decision 0018).

- **features.py**: `FeatureBuilder` gets one sensor interval at a time and returns the features for that
  moment, so it cannot use later data. The dataset and live forecasts use the same class.
- **dataset.py**: reads runs, adds the arrivals that followed, and saves `dataset.npz` and
  `dataset.json` (seeds, runs, feature names, versions, hash). Runs may come from several networks; a row's
  `lane` then points into the ids of all their lanes. `load()` checks the hash and the seeds;
  `Dataset.rows("train")` and `rows("tuning")` select a split.
- **model.py**: training, saving, loading, predicting, and `TrafficForecast` 2.0.0 messages.
- **scores.py**: errors next to the two simple forecasts, and how often the range holds. All scores of
  the committed model are in its `model.json`.
- **live.py**: `LiveForecaster` forecasts during a run from the sensor reports in memory and builds the
  `ForecastReport` 1.0.0, which puts the real arrivals next to the forecasts. `create()` refuses test
  seeds and other road networks (`ForecastsUnavailable`).
- **final_test.py**: scores a finished model on the test seeds. **Run it once, in step 28**, for the
  final model. After that the test seeds cannot judge a changed model any more. It scores the scenarios the
  model was trained on; `--scenarios` adds others, scored apart as traffic the model never saw (decision 0026).

Rules:
- Only `metadata.json`, `detectors.jsonl`, `signals.jsonl` and `summary.json` are read. Never read
  `observations.jsonl` (exact simulator state) or `demand.json` (contains the future).
- Runs with a test seed, or with a seed outside the split, are refused. Training accepts only training
  seeds, and a model that lists other seeds cannot be loaded.
- A changed model gets a new version and directory; never overwrite a committed one.
- Sensors must report every 5 s (the default 1 s step does).

Tests: `.venv\Scripts\python.exe -m pytest services/forecasting/tests`. XGBoost is the optional extra
`model`; building the dataset does not need it.
