# Forecasting

Owner: Forecasting. Forecasts how many vehicles will arrive on every incoming lane in the next four
15 s blocks: the features and training dataset (step 18, decision 0016) and the model (step 19,
decision 0017). Runs started through the API forecast live (step 20, decision 0018).

```powershell
.venv\Scripts\python.exe -m pip install -c constraints.txt -e services/simulation -e "services/forecasting[model]"
# 1. Simulate the training and tuning seeds (about 10 min with 8 processes, 0.5 GB):
.venv\Scripts\python.exe -m traffic_simulation.collect --output artifacts/forecast-runs --workers 8
# 2. Build the dataset (about 1 min):
.venv\Scripts\python.exe -m traffic_forecasting --runs artifacts/forecast-runs --output artifacts/forecast-dataset
```

The second command prints a hash of the data. The same runs always give the same hash.

```powershell
# 3. Train the model and score it on the tuning seeds (about 2 min):
.venv\Scripts\python.exe -m traffic_forecasting.train --dataset artifacts/forecast-dataset --output artifacts/forecast-model
```

You don't need any of this to use the model: `arrivals-1` is in `src/traffic_forecasting/models/`.

```python
from traffic_forecasting.model import load
prediction = load().predict(features)      # FeatureBuilder.features(): one row per lane
prediction.expected, prediction.low, prediction.high       # vehicles until 15, 30, 45 and 60 s
```

Scores on the ten tuning seeds, which the model was not trained on (errors in vehicles):

| Arrivals within | 15 s | 30 s | 45 s | 60 s |
| --- | --- | --- | --- | --- |
| Average number | 1.27 | 2.54 | 3.82 | 5.09 |
| Error: same as the last period | 1.24 | 2.03 | 2.41 | 2.61 |
| Error: average of the last 5 min | 1.00 | 1.49 | 1.85 | 2.12 |
| Error: model | 0.76 | 1.11 | 1.40 | 1.68 |
| True number inside the range (intended: 80% or more) | 87% | 82% | 80% | 81% |

- **features.py**: `FeatureBuilder` gets one sensor interval at a time and returns the features for that
  moment, so it cannot use later data. The dataset and live forecasts use the same class.
- **dataset.py**: reads runs, adds the arrivals that followed, and saves `dataset.npz` and
  `dataset.json` (seeds, runs, feature names, versions, hash). `load()` checks the hash and the seeds;
  `Dataset.rows("train")` and `rows("tuning")` select a split.
- **model.py**: training, saving, loading, predicting, and `TrafficForecast` 2.0.0 messages.
- **scores.py**: errors next to the two simple forecasts, and how often the range holds. All scores of
  the committed model are in its `model.json`.
- **live.py**: `LiveForecaster` forecasts during a run from the sensor reports in memory and builds the
  `ForecastReport` 1.0.0, which puts the real arrivals next to the forecasts. `create()` refuses test
  seeds and other road networks (`ForecastsUnavailable`).
- **final_test.py**: scores a finished model on the test seeds. **Run it once, in step 28**, for the
  final model. After that the test seeds cannot judge a changed model any more.

Rules:
- Only `metadata.json`, `detectors.jsonl`, `signals.jsonl` and `summary.json` are read. Never read
  `observations.jsonl` (exact simulator state) or `demand.json` (contains the future).
- Runs with a test seed, or with a seed outside the split, are refused. Training accepts only training
  seeds, and a model that lists other seeds cannot be loaded.
- A changed model gets a new version and directory; never overwrite a committed one.
- Sensors must report every 5 s (the default 1 s step does).

Tests: `.venv\Scripts\python.exe -m pytest services/forecasting/tests`. XGBoost is the optional extra
`model`; building the dataset does not need it.
