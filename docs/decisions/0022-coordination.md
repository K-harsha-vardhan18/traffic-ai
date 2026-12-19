# 0022 — Coordinating neighbouring signals

Status: **accepted** 2026-12-19 (approved by the maintainer). No shared contract changes.
Covers step 24: "Coordinate neighbouring signals: upstream departures, travel delays, downstream storage.
*Done when:* controller avoids releasing excess traffic into blocked roads."

## Context
The predictive controller of step 23 already calculates every plan for the whole network: cars it lets
through drive to the next junction, and a full road should hold them back. This step checks whether that
works, and fixes what does not.

## How "releasing traffic into a blocked road" is measured
**Green into a full road:** seconds in which a lane has green and a waiting car, while a road its cars turn
into is full. Full means what it meant for spillback (decision 0013): the queue reaches the start of the road.
It is measured from SUMO's exact data, for the evaluation only; no controller sees it. Given in lane-seconds
per hour.

Cars standing inside a junction were also counted, but that mostly measures left-turners waiting for a gap,
so it is not used.

## What the prototype showed
Outside the repository, on **training** seeds: `varied` 1001-1010 (one hour), `medium` and `high` 1001-1005
(600 s). Average delay, and green into a full road:

| Controller | `varied` | `medium` | `high` |
| --- | --- | --- | --- |
| `predictive`, step 23 | 73.4 s, 52 | 127.3 s, 210 | 214.0 s, 751 |
| **`predictive`, with the changes below** | **72.5 s, 38** | **123.9 s, 2** | **209.6 s, 29** |
| `actuated` | 72.9 s, 109 | 137.5 s, 1156 | 220.4 s, 2233 |
| `max_pressure` | 92.8 s, 41 | 134.3 s, 500 | 216.2 s, 982 |
| `reactive` | 83.2 s, 142 | 139.4 s, 1189 | 223.5 s, 2531 |
| `webster` | 115.4 s, 77 | 137.8 s, 193 | 221.1 s, 662 |
| `fixed_time` | 121.4 s, 238 | 144.2 s, 1150 | 223.5 s, 1565 |

**The 3x4 grid** (12 junctions; the forecast model does not know it, so the last minute is used), seeds
1001-1003, 900 s:

| Controller | `medium` | `high` |
| --- | --- | --- |
| `predictive`, step 23 | 116.6 s, 19 | 244.4 s, 917 |
| **`predictive`, with the changes below** | **115.2 s, 0** | **241.4 s, 8** |
| `actuated` | 121.0 s, 1879 | 261.2 s, 3969 |
| `max_pressure` | 128.7 s, 121 | 265.9 s, 660 |

No collisions and no teleports.

**Why step 23 still gave green into full roads**
1. **The model never saw a road between junctions as full.** It assumed a full road holds one car per 7.5 m:
   38 cars on 286 m. In SUMO such a road blocks at about 24 cars (12 m per car). When the queue reaches the
   start of the road, the cars at its front are already moving off again. Ignoring full roads altogether gave
   exactly the same results, so that part of the model never acted.
2. **Arrivals from the neighbours' plans were worse than the forecast.** On roads between junctions the model
   took the cars that its own plans for the neighbours would send. With the forecast instead, as on roads
   from outside, delay was lower on every scenario. The forecast already learns from what the junction
   before sends (decision 0016: its departures and its signal are features), so upstream departures and
   travel times are in it.

**Tried and dropped**
- Planning every junction a second time against its neighbours' new plans: no clear gain (72.9 s on `varied`,
  worse on `medium`).
- Counting waiting on roads between junctions at half weight: clearly worse (81 s on `varied`, 136 s on
  `medium`), and four to five times more green into full roads.

## Decision

### 1. When a road between junctions is full
A new value, `blocking_spacing_m`: road per car when a road between junctions blocks. It is measured on
training seeds: cars on the road at the moment its queue reaches the start (about 12 m). Roads from outside
keep 7.5 m: when they are full, cars wait outside, and the model already counts that. The queueing model and
the planner use the same value, and the check against SUMO (decision 0019) is repeated.

### 2. Arrivals on roads between junctions come from the forecast
As on roads from outside, or from the last minute where there is no forecast. The model still knows where
the cars of each lane go, so a full road ahead still holds them back.

### 3. Comparisons report green into a full road, for every controller
`compare` adds it next to spillbacks, collisions and teleports.

### 4. Settings
The tuning of decision 0021 is repeated with the same grid on the same tuning seeds, because the model
changes. The forecast range stays as chosen there unless the repeated tuning picks something else.

## How it will be checked
1. **Done when, in SUMO:** on `medium`, `high`, `varied` and the 3x4 grid, `predictive` gives less green into
   full roads than every other controller.
2. **A road ahead that is full gets no cars:** a junction whose road ahead is full and stays red keeps that
   direction red (planner test), and the same in SUMO with a broken-down car on a road between junctions.
3. The measure itself equals a calculation by hand.
4. The planner still gives the same results as `QueueModel`, with arrivals for all or for some roads.
5. The full comparison on the tuning seeds, with all six controllers and the fairness figures of step 23.
6. Results of the other five controllers stay identical.

## Results (as built)

### Blocking spacing
Measured by `check --fit` on the training seeds (`collect --exact` now writes `full_roads.json`): 364 moments
when a road between junctions became full, 12.15 m per car on average (10/50/90%: 9.3/12.4/14.3 m); the
tuning seeds give 11.8 m. `parameters.json` has 12.2 m; the other values were fitted again with it.

### The check of the queueing model got worse
Congested lanes, tuning seeds, error in cars 15/30/60 s ahead:

| Parameters | model alone | in use |
| --- | --- | --- |
| step 23 (7.5 m everywhere) | 0.95 / 1.51 / 2.19 | 1.47 / 2.05 / 2.56 |
| step 24 (12.2 m between junctions) | 1.06 / 1.74 / 2.64 | 1.62 / 2.33 / 3.14 |

The model now expects too many cars upstream of a full road (W_J1 +4.7, S3 +4.6, J1_J2 +2.9 on average).
In SUMO a road between junctions holds 30-37 cars at most, but becomes full at about 24: after the queue
reaches the start, cars keep squeezing in while it closes up. The model stops them at 24, so it holds the
junction before too early. For the controller this is the safe side: it gives green into a full road less
often, and the delay is lower, not higher (below). A model that lets cars squeeze in is left for later.

### Comparison on the tuning seeds
Settings tuned again (`tune`, the same grid of 16 plus the three kinds of forecast): long-wait weight 0.75,
horizon 90 s, shortest green 10 s, forecast `expected` (range 114.5 s, last minute 115.2 s; the expected one
is cheaper and wins). `python -m traffic_simulation.compare`, all six controllers, ten tuning seeds. Delay,
and green into a full road in lane-seconds per hour:

| Controller | `varied` | `low` | `medium` | `high` |
| --- | --- | --- | --- | --- |
| **`predictive`** | **114.1 s, 8** | **19.1 s, 0** | **129.2 s, 29** | **208.7 s, 263** |
| `actuated` | 124.1 s, 188 | 22.6 s, 0 | 140.3 s, 1312 | 224.4 s, 3913 |
| `reactive` | 132.6 s, 204 | 25.5 s, 0 | 139.9 s, 940 | 221.4 s, 3206 |
| `max_pressure` | 136.6 s, 44 | 31.3 s, 0 | 137.4 s, 394 | 215.1 s, 1046 |
| `webster` | 164.0 s, 46 | 28.6 s, 0 | 141.8 s, 101 | 218.6 s, 702 |
| `fixed_time` | 168.6 s, 164 | 34.5 s, 0 | 144.4 s, 742 | 221.8 s, 1634 |

- `predictive` gives the least green into full roads everywhere (check 1). Spillbacks between junctions,
  step 23 -> now: `varied` 26 -> 15, `medium` 22 -> 12, `high` 62 -> 61.
- Delay, step 23 -> now: `varied` 115.4 -> 114.1 s, `low` 20.0 -> 19.1, `medium` 129.2 -> 129.2, `high`
  210.5 -> 208.7. Against the next best, same seeds: `actuated` on `varied` -10.0 s +- 10.5 (better on 7 of
  10 seeds, so still not certain); `max_pressure` on `medium` -8.2 s +- 2.4 and on `high` -6.3 s +- 1.9
  (10 of 10).
- **Worse on `high`:** 27.8% of the cars wait over 5 minutes (step 23: 19.8%; `max_pressure` 17.9%). It keeps
  the main road W-E moving (95 s against about 200 s for the others) and the side roads pay for it.
- The other five controllers give exactly the results of step 23 (check 6). No collisions, no teleports.

**3x4 grid**, tuning seeds 2001-2003, 900 s (outside the repository, as in the prototype):

| Controller | `medium` | `high` |
| --- | --- | --- |
| **`predictive`** | **120.7 s, 5** | **242.5 s, 253** |
| `actuated` | 131.7 s, 2017 | 259.0 s, 3801 |
| `reactive` | 134.0 s, 1729 | 267.6 s, 5565 |
| `max_pressure` | 137.7 s, 216 | 263.3 s, 500 |
| `webster` | 143.3 s, 1891 | 259.9 s, 2544 |
| `fixed_time` | 163.9 s, 2227 | 289.8 s, 3195 |

### A broken-down car on a road between junctions: not passed
Check 2 in SUMO does not hold as hoped. `varied`, seed 1015 (training), a broken-down car on J3_J2 from
1154 s for 296 s, green into the full J3_J2 in lane-seconds over 1500 s: `predictive` 268, `reactive` 276,
`fixed_time` 279, `max_pressure` 317, `actuated` 323. The least, but hardly. At J3 every lane has a movement
into J3_J2, so every green feeds it, and the model holds back only the share of cars turning there. The planner test (a full road ahead that stays full
gets no green) holds. CI runs `high` for 400 s instead of a run with a broken-down car: the fixed signals
give green into full roads there for 92 s, `predictive` for 19 s (the test demands less than a quarter).

**Tried and dropped:** treating a road as full when its `advance` sensor is occupied (60% or 90% of the
time): worse on seed 1015 (133 s against 114 s delay) and on `varied` (71.3 s against 70.6 s).

## Known limits
- **12 m per car holds for this network and its speeds.** Other road lengths or speeds would have to be
  measured again; step 26 does that for larger networks.
- **Prototype results come from few seeds.** On `varied` the change is within the noise (0.9 s). The fair
  result comes from the tuning seeds, the final one from the test seeds in step 28.
- **The grid has no forecast model,** so the last minute is used there. Whether a model trained on the grid
  helps is a question for step 26.

## Left out on purpose
Green waves (fixed offsets between junctions): the planner already plans for the cars that arrive. Also the
API and the Runs page (step 25), and larger networks (step 26).

## Cost
Repeated tuning and comparison: about 250 one-hour runs, about an hour and a half with 8 processes. CI gets
the new tests and one short run with a blocked road.
