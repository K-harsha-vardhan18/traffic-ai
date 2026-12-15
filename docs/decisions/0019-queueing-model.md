# 0019 — Queueing model, checked against SUMO

Status: **accepted** 2026-12-15 (approved by the maintainer: "Approve, build it"). No shared contract
changes. Implemented on branch `feature/queueing-model`; see "Implementation notes" at the end.
Covers step 21: "Implement the queueing model: arrivals, departures, signal capacity, finite road
storage. *Done when:* queue predictions pass conservation and boundary-condition tests." Includes
change 4 (check the model against SUMO, "implement" on 2026-12-15) and prepares change 9 (turn lanes
and turn phases, "implement" on 2026-12-15, the generator option is built in step 26).

## Context
The optimizer of step 23 must answer: "if these signals stay green this long, how many cars will be
waiting on each road?" It needs a model that answers in milliseconds, so that it can try many timings.
SUMO is far too slow for that and a real controller does not have it.

## What the measurements showed
Prototype outside the repository, `varied` runs of one hour, each seed with fixed signals and with
random green times (10-60 s). Values were chosen on training seeds 1001-1006 and scored on tuning
seeds 2001-2005. No test seed was used.

**Left turns limit the side roads.** On north and south roads a third of the cars turn left, must wait
for a gap, and hold up everyone behind them on the single lane. With a long queue and a free exit, one
30 s green lets through about 12 cars on straight-only roads and about 6 on side roads (10% of the
greens: 1 or fewer; 10%: 10 or more). Textbook values (1,900 cars per hour of green) expect about 15.

**Error 60 s ahead**, in cars on the road, for lanes with 8 or more standing cars at the start. The
model gets the real arrivals and signals, so this is the error of the model alone:

| Prediction | `varied`, tuning seeds | `medium`, seed 42 | `high`, seed 42 |
| --- | --- | --- | --- |
| Textbook values | 6.2 (-6.1) | 5.7 (-5.5) | 5.6 (-5.4) |
| Nothing changes | 3.4 (+1.2) | 2.2 (0.0) | 2.1 (+0.1) |
| Proposed model, fixed rates | 2.7 (-0.9) | 2.8 (-0.7) | 2.8 (-0.8) |
| **Proposed model, self-adjusting rates** | **2.3 (-0.3)** | **1.9 (-0.6)** | **1.9 (-0.6)** |

Mean absolute error, with the bias in brackets (negative: the model expects too few cars). Fixed rates
alone lose to "nothing changes" in the jammed scenarios, so the self-adjusting rates are needed.

## Proposal

### 1. The model
A new module `traffic_optimization/queueing.py`, pure Python, without SUMO. It moves forward in 1 s
steps. Numbers of cars may be fractions, because they are expected values. For every incoming lane:

1. **Arrivals** enter at the `advance` sensor. They come from the forecast, or from recorded sensor
   counts in the check.
2. **Driving:** a car joins the queue when it reaches its back, at 12 m/s.
3. **Departures:** on green, queued cars leave at the lane's rate, after a short start delay. A few more
   leave on yellow. On red nobody leaves.
4. **Finite storage:** a road holds its length / 7.5 m cars, as in decision 0013. If the road behind the
   junction is full, nobody can enter it. On a shared lane, a car that cannot go on holds up those
   behind it. Arrivals that do not fit on an entry road wait outside and are counted there.

| Given to the model | Returned by the model |
| --- | --- |
| cars on each road and in its queue now (the sensor estimates) | cars on the road, waiting cars and departures per lane over time |
| expected arrivals per lane | cars waiting outside the network |
| a signal plan: any list of phases and durations | seconds in which a full road blocked a lane |
| road facts: length, movements, where each one leads, share of each | total delay in car-seconds, which step 23 minimizes |

Arrivals on roads between junctions come from the forecast, or from the model's own departures
upstream. Both are supported; step 24 (coordination) decides which one to use.

### 2. How fast a queue leaves
- **Starting values**, measured on training seeds: about 0.40 cars/s of green for a lane that has
  priority. For a lane where turning cars must give way, about 0.40 for the first 5 s and then 0.17.
- **Self-adjusting:** while a lane has a queue and green, the `stop` sensor shows how fast it really
  empties. The rate moves from the starting value towards this, and old observations fade over about
  10 minutes. Trucks, left turns and crowded exits are then included without being known separately.
- It uses only sensor data, so a controller may use it (decision 0014).

### 3. Ready for turn lanes (change 9)
Lanes, movements and phases are lists of any length. Each movement has its own signal, and "has
priority" or "must give way" comes from SUMO's phase (`G` or `g`). A turn lane is then one more lane and
a turn phase one more phase. Step 21 tests this with a hand-made junction; the values for turn lanes are
measured in step 26, when such networks exist.

### 4. The check against SUMO (change 4)
- `python -m traffic_simulation.collect --exact` also keeps `observations.jsonl`, the true values. It
  refuses test seeds, as before.
- `python -m traffic_optimization.check` fits the starting values on training seeds 1001-1010 and scores
  the model on all ten tuning seeds, with fixed and with random green times.
- It reports mean absolute error and bias per lane for 15, 30, 45, 60 and 90 s ahead, for all situations
  and for congested ones, next to "nothing changes" and the textbook values.
- It scores the model twice: with the real start and arrivals (the error of the model alone), and with
  the sensor estimates and the forecasts of step 19 (what the optimizer will really get; up to 60 s).
- The fitted values, their seeds and all scores are committed as `parameters.json`.
- True values are used only for fitting offline and for scoring. The model cannot read them.

## How it will be checked
1. **Conservation:** cars at the start + arrivals = cars at the end + departures, per lane and for the
   whole network, in every second, also with random inputs.
2. **Boundaries:** empty road; always red; always green; no arrivals; never below zero; never above
   storage; a full exit stops its feeders and releases them again; arrivals that do not fit wait outside.
3. **Hand-worked cases** for the start delay, yellow, left turns, two, three and four phases, and a turn
   lane.
4. **Self-adjusting rate:** moves towards what the sensor shows, ignores times without a queue, and fades.
5. **Against SUMO:** on the tuning seeds, the model must beat both "nothing changes" and the textbook
   values in congested situations 60 s ahead. If it does not, I report that instead of calling it done.
6. Simulation results stay identical, and fitting on a tuning or test seed fails.
7. Time per prediction for the whole corridor is measured and reported.

## Known limits
- **Cars that creep count as waiting.** SUMO counts only cars standing still. During a long red the
  model's queue was therefore about 6 cars higher than SUMO's on long queues. The number of cars on the
  road has no such mismatch, and delay follows from it, so it is the main measure. Both are reported.
- **The order of cars is unknown.** Whether the first car in line turns left cannot be predicted, so side
  roads stay less certain than main roads (error 2.5 against 1.9).
- **Blocked exits are barely measured yet.** They were rare in the prototype runs, so the rule is tested
  by hand-worked cases first. Steps 24 and 27 look at it in real spillback.
- **Incidents** are visible only through the falling rate, some time after they begin.
- **In the prototype** the self-adjusting rate used the true number of cars to decide whether there was a
  queue. The real one uses the sensor estimate, so its results may be slightly worse.

## Left out on purpose
A controller or optimizer (steps 22 and 23), anything on the dashboard, new API routes or tables, and the
turn-lane generator option (step 26).

## Cost
About 10 minutes of computing once for the 40 simulations, not repeated in CI. CI gets the unit tests and
one short check against SUMO.

## Implementation notes
- **Code:** `services/optimization/src/traffic_optimization/`: `queueing.py` (the model), `tracking.py`
  (`RoadTracker`: start of a prediction and self-adjusting rates, from sensors only), `check.py` (fitting
  and scoring), `parameters.json` (values, seeds, all scores). Every run's `metadata.json` now also has
  `signals`: the phases of each intersection, and the lane, exit and share of every movement. The shares
  follow from the route set, like a traffic survey; they say nothing about a single run.
- **Fitted on training seeds 1001-1010:** 12 m/s, 1 s start delay, 0.42 cars/s with priority, 0.19 when
  giving way, 0.1 on yellow, 3 s from one road to the next. Rates: the sensor counts as much as the
  starting value after 20 s of green with a queue, and old observations fade over 5 minutes (the
  proposal said about 10). A second fit gave the same values.

**Final result, tuning seeds 2001-2010, congested lanes, 60 s ahead.** Error in cars (bias):

| Prediction | All | Fixed signals | Random greens |
| --- | --- | --- | --- |
| Nothing changes | 3.50 (+1.40) | 2.73 (+0.77) | 4.25 (+1.99) |
| Textbook values | 6.08 (-6.03) | 5.99 (-5.96) | 6.16 (-6.10) |
| **Model alone** (real start and arrivals) | **2.20 (-0.22)** | 2.06 (-0.30) | 2.33 (-0.15) |
| **As an optimizer gets it** (sensor estimates, forecasts) | **2.55 (-0.34)** | 2.28 (-0.27) | 2.80 (-0.41) |

In all situations the errors are 2.58, 1.81, 0.94 and 1.79. Both variants pass the mark of check 5.

**Jammed scenarios**, three tuning seeds each, one hour, congested lanes, 60 s ahead:

| Prediction | `medium` | `high` |
| --- | --- | --- |
| Nothing changes | 3.34 (+0.48) | 3.33 (+0.62) |
| Textbook values | 6.14 (-5.90) | 6.07 (-5.85) |
| Model alone | 2.38 (-0.54) | 2.42 (-0.56) |
| As an optimizer gets it | **3.42 (-2.53)** | 3.14 (-2.24) |

In use, the model is no better than "nothing changes" on `medium`, and only slightly better on `high`.
The main cause is the forecast, which expects too few cars there (decision 0018). Retraining is decided
in step 25 or 26.

**Changes to the design**
- **Cars before the advance sensor.** When a queue reaches back to that sensor, about 2 more cars stand
  in the 15 m before it and are not counted. If the sensor was covered at least half of an interval in
  the last 60 s, the tracker now adds them. Measured on training seeds, this lowers the error at the
  start on congested lanes from 1.2 to 0.9 cars (`varied`) and from 1.6 to 0.5 (`medium`). On the tuning
  seeds, the error in use fell from 2.89 to 2.55.
- **True values come from `updates.jsonl`**, not `observations.jsonl`: it has the same numbers and also
  the signal state of every second.
- **The number of cars getting through before the first left turn** follows from the share of left turns:
  (1 - p) / p, so 2 cars for a third. That replaces the fixed 5 s of the proposal, which is the same here.

**What remains weak**
- **Incidents.** Around a broken-down car the sensors lose sight of the queue (decision 0014), and the
  error in use is 5.9 cars against 2.8 for "nothing changes". These are 2% of the congested cases.
- **Standing queues.** Late in a red, long queues are predicted 6 cars too high, and even the textbook
  values come closer (4.4 against 6.6). The model counts creeping cars, SUMO does not. Do not compare
  its queue with limits that were made for standing cars.
- **Arrivals from the model's own departures** instead of the forecast: 2.31 instead of 1.38 on roads
  between junctions, with real arrivals at the entries. Step 24 decides when that is worth it.

**Cost:** one prediction for the 12 lanes takes 4 ms for 60 s and 6 ms for 90 s, so about 250 timings
per second. The 40 runs took 5 minutes and 0.6 GB, fitting and scoring another 5.
