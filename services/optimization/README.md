# Optimization

Owner: Optimization. The queueing model (step 21, decision 0019) answers "if the signals follow this
plan, how many cars will be on each road?" The predictive controller (step 23, decision 0021) asks it
about 200 plans per junction every 5 s and uses the one with the least waiting.

```powershell
.venv\Scripts\python.exe -m pip install -c constraints.txt -e services/simulation -e "services/forecasting[model]" -e services/optimization
.venv\Scripts\python.exe -m pytest services/optimization/tests
```

## The predictive controller

```powershell
.venv\Scripts\python.exe -m traffic_simulation --scenario varied --seed 2001 --controller predictive --output artifacts/predictive-run
# Compare it with the others on the same cars (tuning seeds):
.venv\Scripts\python.exe -m traffic_simulation.compare --output artifacts/comparison --workers 8
# Choose its settings again (200 one-hour runs, about an hour), writes a new predictive.json:
.venv\Scripts\python.exe -m traffic_optimization.tune --output artifacts/predictive-tuning --workers 8
```

- **controller.py**: what is known now. Queue estimates and discharge rates, the arrival forecast, how long
  the first car of each lane has been there, and how long each road with a waiting car has been red.
- **planner.py**: `PlanModel` is the queueing model for many plans at once (numpy, same results);
  `Planner` picks the green times. It only sets the current green and plans again 5 s later.
- **tune.py**, **predictive.json**: the settings, how they were chosen, and all scores.

Rules it keeps: greens between the scenario's limits; yellow and all-red untouched; a road with a waiting
car is not red for more than `longest_red_s` (120 s). If that is impossible, the plan that exceeds it least
is used. Waiting on a road counts more, the longer its first car has been there (`long_wait_weight`).

Forecasts exist only for the network that the arrival model was trained on. On other networks, and in the
first minute, the average of the last minute is used. Test seeds are refused until plan step 28.

## The queueing model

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
  code here that reads true values, and only offline. Test seeds are refused. How a green begins
  (`start_delay_s`, `head_start`) is measured directly, from the cars that left after 5, 10, ... 30 s.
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
| Model alone (real start and arrivals) | 0.95 | 1.51 | 1.93 | 2.19 |
| As an optimizer gets it (sensors and forecasts) | 1.47 | 2.05 | 2.36 | 2.56 |

Known weak spots: queues behind an incident, standing queues (the model also counts creeping cars), and
`medium` and `high`, where the forecast expects too few cars. Details are in decision 0019.
