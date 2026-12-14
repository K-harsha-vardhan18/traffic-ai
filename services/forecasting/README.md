# Forecasting

Owner: Forecasting. Forecasts how many vehicles will arrive on every incoming lane in the next four
15 s blocks. Built so far: the features and the training dataset (step 18, decision 0016). The model
follows in step 19.

```powershell
.venv\Scripts\python.exe -m pip install -c constraints.txt -e services/simulation -e services/forecasting
# 1. Simulate the training and tuning seeds (about 10 min with 8 processes, 0.5 GB):
.venv\Scripts\python.exe -m traffic_simulation.collect --output artifacts/forecast-runs --workers 8
# 2. Build the dataset (about 1 min):
.venv\Scripts\python.exe -m traffic_forecasting --runs artifacts/forecast-runs --output artifacts/forecast-dataset
```

The second command prints a hash of the data. The same runs always give the same hash.

- **features.py**: `FeatureBuilder` gets one sensor interval at a time and returns the features for that
  moment, so it cannot use later data. Live forecasts (step 20) must use the same class.
- **dataset.py**: reads runs, adds the arrivals that followed, and saves `dataset.npz` and
  `dataset.json` (seeds, runs, feature names, versions, hash). `load()` checks the hash and the seeds;
  `Dataset.rows("train")` and `rows("tuning")` select a split.

Rules:
- Only `metadata.json`, `detectors.jsonl`, `signals.jsonl` and `summary.json` are read. Never read
  `observations.jsonl` (exact simulator state) or `demand.json` (contains the future).
- Runs with a test seed, or with a seed outside the split, are refused.
- Sensors must report every 5 s (the default 1 s step does).

Tests: `.venv\Scripts\python.exe -m pytest services/forecasting/tests`. XGBoost is the optional extra
`model`; this step does not need it.
