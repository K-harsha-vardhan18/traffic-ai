# Optimization

Owner: Optimization. The queueing model (step 21, decision 0019) answers "if the signals follow this
plan, how many cars will be on each road?" The predictive controller (step 23, decision 0021) asks it
about 200 plans per junction every 5 s and uses the one with the least waiting. Since step 24 (decision
0022) it knows when a road between junctions is full, so it does not give green into it. Since step 25
(decision 0023) the Runs page and the API offer it, and it never stops a run.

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
  `Planner` picks the green times. It only sets the current green and plans again 5 s later. Each junction's
  plans are scored on its neighbourhood (its own roads, the roads it sends cars into and the roads that feed
  it), all junctions in one calculation, each assuming its neighbours keep their last plan (decision 0024).
- **tune.py**, **predictive.json**: the settings, how they were chosen, and all scores.

Rules it keeps: greens between the scenario's limits; yellow and all-red untouched; a road with a waiting
car is not red for more than `longest_red_s` (120 s). If that is impossible, the plan that exceeds it least
is used. Waiting on a road counts more, the longer its first car has been there (`long_wait_weight`).

Forecasts exist only for the networks that the arrival model was trained on (`arrivals-2`: the corridor and
`grid`; the game has a permission for its own junction, decision 0027). On other networks, and in the first minute, the average of the last minute is used. The forecast is used for every road, also for roads
between junctions: it predicted their arrivals better than the model's own plans for the neighbours
(decision 0022). Test seeds are refused until plan step 28.

It never stops a run (decision 0023). A decision that fails, or gives a command outside the limits, gives no
command: the signals keep their own program until the next decision 5 s later. Without its forecast model it
uses the last minute. controller.json says how often that happened, which forecast was used and how long the
decisions took (about 0.1 s on the corridor, 0.35 s on `grid`: 12 junctions with 4 greens each; in an API run
in Docker about 0.5 s on `grid`, so it runs at about 5 times real time there).

Under spillback (decision 0025, scenario `grid-jam`: the grid with 400-600 cars per hour at each entry) it keeps
jams local on every tuning seed: at most two roads in a row fill up, against up to 12 with `actuated` and
`reactive`. On delay it is level with `webster` there (239 s against 234 s, not certain either way), because
most of the delay is cars waiting to enter a network that runs at capacity.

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
A lane between junctions that is left out gets the cars that the model itself sends there (in `PlanModel`:
a column of NaN).

A road between junctions is full with fewer cars than standing cars would need (`blocking_spacing_m`, about
12 m per car instead of 7.5 m): when its queue reaches its start, the cars at its front are already moving
off. Cars keep squeezing in after that as the queue closes up, which the model leaves out (decision 0022).

- **queueing.py**: the model. Pure Python, 1 s steps, any number of lanes and phases, limited road length.
- **tracking.py**: the start of a prediction, and how fast each lane really empties. Sensors only.
- **check.py**: fits the values on training seeds and scores them against SUMO on tuning seeds. The only
  code here that reads true values, and only offline. Test seeds are refused. How a green begins
  (`start_delay_s`, `head_start`) is measured directly, from the cars that left after 5, 10, ... 30 s;
  `blocking_spacing_m` too, from the cars on a road whenever its queue reached its start (full_roads.json).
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
| Model alone (real start and arrivals) | 1.06 | 1.74 | 2.26 | 2.64 |
| As an optimizer gets it (sensors and forecasts) | 1.62 | 2.33 | 2.79 | 3.14 |

Up to step 23, with room for 38 cars on a road between junctions, the model alone was off by 2.19 cars at
60 s and as an optimizer gets it by 2.56. Full roads at 24 cars make the junction before them wait too soon:
in SUMO cars still squeeze in. The controller is better for it all the same (decision 0022).

Known weak spots: queues behind an incident, standing queues (the model also counts creeping cars),
roads that keep filling after their queue reached their start, and `medium` and `high`, where the forecast
expects too few cars. Details are in decisions 0019 and 0022.
