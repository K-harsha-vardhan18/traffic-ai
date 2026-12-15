# Optimization

Owner: Optimization. So far: the queueing model (step 21, decision 0019). It answers "if the signals
follow this plan, how many cars will be on each road?" The optimizer (step 23) does not exist yet.

```powershell
.venv\Scripts\python.exe -m pip install -c constraints.txt -e services/simulation -e "services/forecasting[model]" -e "services/optimization[check]"
.venv\Scripts\python.exe -m pytest services/optimization/tests
```

```python
from traffic_optimization.queueing import Network, QueueModel
from traffic_optimization.tracking import RoadTracker, yielding_lanes

network = Network.from_metadata(metadata)           # lanes and signals of a run's metadata.json
tracker = RoadTracker(network, yielding_lanes(network, metadata["signals"]))
tracker.add(5, sensors, signals, queues)            # every 5 s: what the sensors reported
plan = {"J1": [("rrrGGgrrrGGg", 20), ("rrryyyrrryyy", 3), ...], ...}       # must cover the whole time
prediction = QueueModel(network).predict(tracker.start(), plan, arrivals, seconds=60)
prediction.lanes["J1_J2_0"].vehicles                # one value per second; also waiting, departures, ...
prediction.delay_s                                  # car-seconds spent waiting, to be minimized
```

`arrivals` are cars per second at each lane's `advance` sensor; `per_second` makes them from a forecast.
A lane between junctions that is left out gets the cars that the model itself sends there.

- **queueing.py**: the model. Pure Python, 1 s steps, any number of lanes and phases, limited road length.
- **tracking.py**: the start of a prediction, and how fast each lane really empties. Sensors only.
- **check.py**: fits the values on training seeds and scores them against SUMO on tuning seeds. The only
  code here that reads true values, and only offline. Test seeds are refused.
- **parameters.json**: the fitted values, the seeds they come from, and every score.

## Check it against SUMO

```powershell
# 40 one-hour runs with the true values: about 5 min with 8 processes, 0.6 GB.
.venv\Scripts\python.exe -m traffic_simulation.collect --exact --seeds (1001..1010 + 2001..2010) --workers 8 --output artifacts/queue-runs
# Fit and score (about 5 min). Without --fit it scores the committed values.
.venv\Scripts\python.exe -m traffic_optimization.check --runs artifacts/queue-runs --output artifacts/queue-check --fit
```

Average error in cars on the road, on lanes with a queue of 8 or more, ten tuning seeds:

| Ahead | 15 s | 30 s | 45 s | 60 s |
| --- | --- | --- | --- | --- |
| Nothing changes | 1.78 | 3.07 | 3.62 | 3.50 |
| Textbook values | 1.94 | 3.70 | 5.04 | 6.08 |
| Model alone (real start and arrivals) | 0.96 | 1.52 | 1.94 | 2.20 |
| As an optimizer gets it (sensors and forecasts) | 1.46 | 2.02 | 2.34 | 2.55 |

Known weak spots: queues behind an incident, standing queues (the model also counts creeping cars), and
`medium` and `high`, where the forecast expects too few cars. Details are in decision 0019.
