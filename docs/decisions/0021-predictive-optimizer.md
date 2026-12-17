# 0021 — Predictive optimizer, with a limit on red

Status: **accepted** 2026-12-17 (approved by the maintainer: "Approve, build it"). No shared contract
changes. Implemented on branch `feature/predictive-optimizer`; see "Implementation notes" at the end.
Covers step 23: "Build a predictive optimizer: forecast arrivals + queue estimates -> feasible green-time
allocations. *Done when:* optimizer produces valid timings within constraints." Includes change 6
(fairness limit on waiting, "implement" on 2026-12-16) and the comparison of change 5 (with and without
the forecast range).

## Context
Forecasts (step 19), queue estimates (step 17a) and a model that predicts queues for any signal plan
(step 21) exist. This step connects them: every 5 s, try many signal plans in the model and use the best.

## What the prototype showed
Outside the repository, on **training** seeds. Delay is measured as in decision 0020: the time lost per car,
including cars still on the road at the end and the time cars wait to enter the network.

**`varied`, one hour, seeds 1001-1020.** "Over 5 min" is the share of cars that wait longer than that.

| Controller | Average delay | Side roads | Main road | Longest wait | Over 5 min, side roads |
| --- | --- | --- | --- | --- | --- |
| **Prototype** | **61.1 s** | 64 s | 60 s | 776 s | 2.6% |
| `actuated` | 62.1 s | 64 s | 64 s | 879 s | 2.5% |
| `reactive` | 71.6 s | 74 s | 71 s | 940 s | 2.9% |
| `max_pressure` | 80.1 s | 89 s | 61 s | 946 s | 3.2% |
| `webster` | 100.9 s | 111 s | 80 s | 1127 s | 6.2% |
| `fixed_time` | 104.3 s | 103 s | 117 s | 956 s | 5.3% |

- Against `reactive` it saves 10.5 s (95% interval ±2.4), against `fixed_time` 43 s (±10).
- **Against `actuated` it is a tie:** 1.1 s better, ±2.6.

**`low`, `medium`, `high`**, 600 s, seeds 1001-1010, average delay:

| Controller | `low` | `medium` | `high` |
| --- | --- | --- | --- |
| **Prototype** | **20.3 s** | **128.4 s** | **213.1 s** |
| Best baseline | 23.8 s (`actuated`) | 133.5 s (`max_pressure`) | 215.5 s (`max_pressure`) |

**What made the difference**
- **Long waits must count extra.** The plain version looks 90 s ahead, so it does not see that a queue may
  last 15 minutes. It kept serving the main road and let single side roads starve: 729 s of average delay
  on one road for a quarter of an hour, against 239 s with `actuated`. Counting long waits extra lowers the
  average delay by 4.1 s (±3.8) and the longest wait from 899 to 776 s.
- **In permanent overload this costs something.** On `high` the plain version has 207 s instead of 213 s,
  but then 38% instead of 24% of the side-road cars wait over 5 minutes.
- **The queueing model was too optimistic about the start of a green:** by about one car per green on side
  roads and half a car on main roads. Switching looked too cheap and greens became too short. Correcting
  this lowered the delay from 78.2 to 74.1 s (seeds 1001-1010). The model's error in congested lanes
  60 s ahead stays 2.1 cars.
- **The forecast range does not help.** Planning for few, expected and many arrivals at once gives 65.3 s
  instead of 61.1 s (4.2 s worse, ±2.5) and takes three times as long.
- **The forecast itself is worth little so far:** 2.3 s (±3.2) against "the next minute is like the last
  one". That is not proven. The forecast model has also seen these seeds in training, so its real value may
  be lower.
- **Tried and dropped:** a cost for cars still waiting at the end of the 90 s (worse, up to 190 s), other
  look-ahead times, a price on switching, and planning the junctions twice (no clear gain).

**The limit on red (change 6).** One busy road (1300 cars per hour) and quiet side roads (25 per hour),
greens allowed up to 300 s, seeds 1001-1003:

| Limit | Longest red with a car waiting | Average delay |
| --- | --- | --- |
| none | 310 s | 31.0 s |
| 120 s | 122 s | 30.6 s |
| 60 s | 62 s | 32.2 s |

With today's networks and greens of at most 60 s no road is red for more than about 70 s, so the limit never
acts there. It matters once there are turn phases (step 26).

## Decision

### 1. How it decides
Every 5 s, for each junction that has green:
1. **Where are the cars?** Queue estimates and learned discharge rates from `RoadTracker` (step 21).
2. **Who arrives?** The forecast for roads that enter the network. Arrivals on roads between junctions come
   from the queueing model, because they depend on the plan. In the first 60 s, and on networks the
   forecast model does not know, the average of the last minute is used.
3. **Try about 200 plans:** when to end this green, and how long the next greens last. Each is calculated
   for the whole network, so cars sent into a full road count as a cost. The other junctions keep the plan
   chosen last.
4. **Take the plan with the lowest cost:** waiting time of all cars in the next 90 s. A road counts extra,
   the longer its first car has been there: `1 + w x minutes`.
5. **Only the current green is set;** the rest is planned again 5 s later.

It can end a green at any full second, not only every 5 s. Green from 5 to 60 s, yellow and all-red stay as
they are, and the runner checks every command as before.

With more than two green phases, the lengths of the next greens are improved one after the other, because
trying all combinations would take too long.

### 2. The limit on red
- **A road with a waiting car gets green after at most 120 s of red** (setting `longest_red_s`). Plans that
  break the limit are only used if no plan keeps it. Yellow counts as red. The optimizer plans for 5 s
  less, because it learns about a waiting car up to 5 s late.
- **If not every limit can be met,** the plan whose worst overshoot is smallest wins. When change 6 was
  explained, I said "the road that has been red longest goes first". That is not possible: the order of
  the phases is fixed, so the optimizer can only shorten the greens before it.

### 3. Code
- `traffic_optimization/planner.py`: many plans at once (numpy) and the choice of the best. It knows nothing
  about SUMO. `QueueModel` stays the reference; a test demands equal results. 200 plans for 90 s take about
  25 ms.
- `traffic_optimization/controller.py`: the controller `predictive`. `traffic_simulation` finds it through a
  Python entry point, so that the simulation package does not depend on the optimizer.
- `queueing.py`: the start delay becomes 2 s, and a new value `head_start` (0.5) corrects the start of green
  on lanes with cars that give way. Both are measured on training seeds, and the check of decision 0019 is
  repeated.
- `Snapshot` also gets the signal of each lane, and `NetworkInfo` which roads feed which. Both are sensor
  data or fixed facts (decision 0014).
- It can be used on the command line, in scenario files and in comparisons. The API, the Runs page and the
  forecasts shown there follow in step 25.
- **Test seeds are refused** for `predictive` until the final comparison in step 28.

### 4. Comparisons report fairness, for every controller
`compare` adds per entry road: average delay, longest wait, share of cars waiting over 5 minutes, and the
longest red with a car waiting.

### 5. Tuning
On the ten tuning seeds, `varied`, by the lowest average delay, as for the baselines. The grid is fixed here
in advance:

| Setting | Values tried |
| --- | --- |
| Extra weight of long waits, per minute | 0, 0.25, 0.5, 0.75 |
| Look-ahead | 60 or 90 s |
| Shortest green | 5 or 10 s |

The winner then runs with the expected forecast, with the range (change 5) and with "like the last minute".
The expected forecast stays unless another one has a lower average delay. `predictive.json` keeps the settings,
the seeds and all scores.

## How it will be checked
1. Every command is valid on `low`, `medium`, `high`, `varied` and a 3x4 grid in real SUMO: greens inside the
   limits, full yellow and all-red, no collisions. Random starting states also give valid plans.
2. The fast model equals `QueueModel` for random plans, queues and arrivals.
3. Worked cases: an empty cross road keeps the green; a full road ahead is not fed; a long wait wins over a
   slightly longer queue.
4. **Change 6:** with one busy and one quiet road, the red limit holds in SUMO; without it, it is broken. A
   junction with four phases (calculated with the queueing model) keeps it too. When it cannot be met, the
   smallest overshoot wins.
5. The controller sees no exact values (the tests of decision 0014), and the same seed gives the same result.
6. Test seeds are refused.
7. Results of the five other controllers stay identical.
8. Where the tuned controller does not win, the results say so.

## Known limits
- **It may not beat `actuated` on `varied`.** The prototype ties with it. `actuated` decides every second.
  The result on the tuning seeds is reported as it is.
- **The prototype's settings were chosen on training seeds** that the forecast model also learned from. The
  tuning seeds give a fairer picture, the test seeds in step 28 the final one.
- **Single seeds vary by 10 s or more** between nearly equal settings. Differences below about 3 s are not
  certain with ten seeds.
- **A run takes about two to three times as long** as with the other controllers.
- **Three junctions so far.** The time per decision grows with the network; step 26 measures that.

## Left out on purpose
Green waves between junctions (step 24), the API, the Runs page and the dashboard (step 25), turn phases in
the generator (step 26), and the report on test seeds (step 28).

## Cost
Tuning: 160 one-hour runs plus 20 for the forecast comparison, about an hour with 8 processes, once. CI gets
the unit tests and a few short runs.

## Implementation notes
- **Code:** `planner.py`, `controller.py`, `tune.py` and `predictive.json` in `traffic_optimization`. The
  entry point is `traffic_simulation.controllers`; `all_controllers()` lists built-in and installed ones.
- **`Snapshot.lane_signals`, `NetworkInfo.lanes` and `NetworkInfo.spec`** are new. `spec` is what the network
  was generated from, so the controller can tell whether the forecast model knows this network.
- **Start of green:** `check --fit` now measures it directly, from the cars that left after 5, 10, ... 30 s
  of green. Result on training seeds 1001-1010: 2 s start delay and `head_start` 0.25, with 0.21 cars per
  second after it (the prototype had 0.5 and 0.19; both give the same delay, 0.4 s apart, ±2.4). The
  model's error 60 s ahead in congested lanes stays the same: 2.19 cars alone (before: 2.20) and 2.56 in
  use (before: 2.55).

**Tuning**, 16 combinations, ten tuning seeds, `varied`:

| Extra weight of long waits | Average delay over the other settings |
| --- | --- |
| 0 | 122.5-130.9 s |
| **0.25** | **115.7**-119.2 s |
| 0.5 | 118.5-120.9 s |
| 0.75 | 120.8-123.8 s |

Chosen: weight 0.25, look-ahead 90 s, shortest green 10 s.

**Forecasts (change 5)** with these settings:

| Forecast | Average delay | Change |
| --- | --- | --- |
| expected | 115.7 s | |
| **range** (few, expected and many arrivals) | **115.4 s** | -0.3 s (±6.0) |
| like the last minute | 120.2 s | +4.5 s (±4.3) |

- **The range was chosen by the rule of section 5, but it is not proven better.** 0.3 s is far inside the
  uncertainty, and on 20 training seeds the prototype was 4.2 s worse with it. A decision takes about 2.5
  times as long (about 270 ms instead of 110 ms, measured on the maintainer's laptop).
- **The forecast now helps:** it saves about 4.5 s compared with "like the last minute". This is just
  outside the uncertainty.

**Result on the ten tuning seeds**, `varied`, one hour:

| Controller | Average delay | Change to `fixed_time` | Wait over 5 min | Longest wait | Spillbacks between junctions |
| --- | --- | --- | --- | --- | --- |
| `predictive` | **115.4 s** | -53 s (±17) | 8.9% | 1350 s | 26 |
| `actuated` | 124.1 s | -45 s (±13) | 10.0% | 1215 s | 52 |
| `reactive` | 132.6 s | -36 s (±12) | 10.1% | 1151 s | 71 |
| `max_pressure` | 136.6 s | -32 s (±12) | 9.6% | 1236 s | 33 |
| `webster` | 164.0 s | -5 s (±10) | 13.3% | 1425 s | 62 |
| `fixed_time` | 168.6 s | | 13.0% | 1299 s | 172 |

**`low`, `medium`, `high`**, same settings, ten tuning seeds, 600 s, average delay:

| Controller | `low` | `medium` | `high` |
| --- | --- | --- | --- |
| `predictive` | **19.9 s** | **129.2 s** | **210.5 s** |
| `actuated` | 22.6 s | 140.3 s | 224.4 s |
| `reactive` | 25.5 s | 139.9 s | 221.4 s |
| `max_pressure` | 31.3 s | 137.4 s | 215.1 s |
| `webster` | 28.6 s | 141.8 s | 218.6 s |
| `fixed_time` | 34.5 s | 144.4 s | 221.8 s |

On each of these three scenarios it is better than every other controller on all ten seeds. No collisions
and no teleports in any run.

**Where it does not win, or not clearly**
- **`varied` against `actuated`:** 8.6 s better on average and on 8 of 10 seeds, but the 95% interval is
  ±11.9 s, so this is not certain yet.
- **The longest single wait is worse** than with four of the five others on `varied`: 1350 s, against 1151 s
  for `reactive`. It is one road, N1 to J1, where more cars arrive than fit through. Fewer cars than with any
  other controller wait over 5 minutes.
- **In overload, more cars wait over 5 minutes than with some others:** 6.6% on `medium` (`fixed_time`
  3.6%) and 19.8% on `high` (`fixed_time` 17.4%). The main road gains most there.
- **The tuning seeds were used for choosing,** so these scores look slightly too good. The fair result comes
  from the test seeds in step 28.

**The limit on red (change 6)** holds in SUMO for one busy and quiet side roads with greens of up to 300 s,
and for a junction with four phases in the queueing model. In the normal scenarios the longest red is 70 s.

**Changes to the design**
- The API accepts `predictive` if somebody asks for it by name, but the Runs page does not list it before
  step 25.
- `comparison.json` has format `traffic-ai/comparison@2`, because of the fairness figures.
- `traffic-forecasting` and numpy are now normal requirements of `traffic-optimization`; its extra `check`
  is gone.

**Results of the other controllers are unchanged:** observations, sensor data, signals, live updates, KPIs,
spillback and summary of eight runs (`fixed_time` on all scenarios, the four others on `varied`) are
identical to `main`.
