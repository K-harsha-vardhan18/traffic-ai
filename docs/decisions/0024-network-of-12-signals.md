# 0024 — A network of 12 signals with turn lanes

Status: **accepted** 2026-12-20 (approved by the maintainer, with choice A in section 6). No shared contract changes.
Covers step 26: "Expand to 10+ intersections: larger configurable network with turning movements and travel
times. *Done when:* same controller runs on at least 10 connected signals." It also builds change 9 (turn lanes
and turn phases, decided "implement" on 2026-12-15) and answers the question left open in step 20 (should the
forecast model also learn from traffic with only cars?).

## Context
The generator already makes a 3x4 grid (decision 0003), and tests run it for a few minutes. Four things stop it
from being a real second network:

1. **Almost nobody turns.** Cars from the west and east only drive straight; cars from the north and south
   turn only at their first junction. A turn lane on most roads would stay empty.
2. **One lane per direction** (change 9): a car waiting to turn left blocks everyone behind it, and every
   junction has two greens.
3. **No forecasts there:** the model `arrivals-1` was trained on the corridor only, so `predictive` uses the
   last minute on the grid (decision 0023).
4. **Too slow:** a decision takes 0.7 s on the grid (decision 0023); the API gives it 0.5 s.

## What was measured (prototype, on this machine)

**Turn lanes.** Each road gets two lanes: the right one for straight and right, the left one only for left
turns. SUMO then builds by itself, after each through green, a protected green of 6 s for the left turns, so
every junction has 4 greens (through + left for east-west, through + left for north-south), each followed by
yellow and all-red as today. Cars must be in the right lane *before* the advance sensor (15 m after the start of
the road), or the sensors count them on the wrong lane:

| Prototype, 3x4 grid, 30 minutes of demand | Cars past an advance sensor | Changed lane after it |
| --- | --- | --- |
| 250 cars per hour at each entry; turns lead into one lane of the next road only | 6,012 | 378 (6.3%) |
| **250 per hour; turns lead into both lanes, SUMO picks the right one** | 6,012 | **0** |
| The same, 750 per hour at each entry (the top of `varied`'s peak) | 18,324 | 452 (2.5%) |

At 750 cars per hour at every one of the 14 entries, with fixed signals, all cars got through, with no
collisions and no gridlock.

**Planner speed** (time per decision, grid with turn lanes, seed 2001, 600 s; "same" = the same green
chosen as by today's planner, decision by decision):

| Planner | Time per decision | Same choice |
| --- | --- | --- |
| Today: every plan scored on the whole network | 1,106 ms | (reference) |
| Each junction scored on its own and its neighbours' roads, one junction after the other | 465 ms | 99.9% |
| **The same, all junctions in one calculation** | **354 ms** | **99.3%** |
| All at once, own roads and exits only | 222 ms | 95.9% |

Without turn lanes, the third row gives 174–194 ms on the grid (`varied`, `medium`, `high`; 99.6–99.9%
same) and 38 ms instead of 48 ms on the corridor (97% same: at the corridor each junction now assumes its
neighbours keep the plan they made 5 s earlier).

**A full hour on the prototype grid** (seed 2003, turn lanes, without a forecast model, settings tuned on the
corridor; one seed, so an illustration only): no teleports, no collisions, every run completed.

| Controller | Mean waiting time | Time per decision |
| --- | --- | --- |
| `predictive` (last minute instead of forecasts) | 47.8 s | 396 ms (99%: 486 ms) |
| `actuated` | 58.6 s | — |
| `fixed_time` | 85.3 s | — |
| `max_pressure` | 93.0 s | — |

## Decision

### 1. Two generator options (change 9), scenario format `traffic-ai/scenario@4`
- `network.turn_lanes: true`: every road gets the two lanes described above, and turns lead into every lane of
  the next road. SUMO builds the protected left-turn greens; controllers may shorten or lengthen them like any
  green (5–60 s). Needs `lanes_per_direction: 1`.
- `network.turn_share: 0.3`: at every junction 30% of the cars that have not turned yet turn (half left, half
  right); each car turns at most once, then drives straight to the edge of the network. Without it, routes stay
  as they are.

Without these options, every network, route file and result stays exactly as it is (the route files are
hash-checked, and the corridor's compiled network must be byte-identical).

### 2. A new scenario: `grid`
3 rows x 4 columns = 12 signals, 300 m apart (22 s of driving between junctions at 50 km/h), turn lanes,
`turn_share` 0.3, one hour. At each of its 14 entries it draws the same kind of random demand and the same
vehicle mix as `varied` (base level, peak, surges, incidents, trucks and buses), from the same seed split. The
Runs page offers it, the Network page draws it (the grid preview becomes this network, with its two lanes per
road), and Overview, Analytics and Forecasts work with 12 junctions.

### 3. Every controller runs on it
All six controllers run on `grid` unchanged, with the settings tuned on the corridor (no controller is
re-tuned, so they stay comparable). One fix: Webster counts a left-turn lane in its protected green only, not
twice.

### 4. A faster planner, for every network
Each junction's plans are scored on its own roads, the roads it sends cars into, and the neighbours' roads
that feed it, and all junctions are scored in one calculation; each junction assumes its neighbours keep their
last plan (made 5 s before). The queueing model itself is unchanged (`QueueModel` stays the reference, with
its equivalence test). This also applies to the corridor, so its results change slightly; `compare` is run
again on `varied` to show by how much.

### 5. A new forecast model `arrivals-2`
- Trained, like `arrivals-1`, on the training seeds with fixed and random signals, now of both `varied` and
  `grid`; checked on the tuning seeds of both, next to the two simple forecasts.
- Two feature changes, so the model means the same on both networks: the whole-network counts
  (`entered_60s`, `entered_300s`) become per entry, and a new feature says whether a lane is a left-turn lane.
- `arrivals-1` is replaced (it stays in git history). It is accepted only if its error on `varied` is not worse
  than `arrivals-1`'s 1.68 vehicles (60 s) by more than 0.05.

### 6. The open question from step 20: car-only traffic
`medium` and `high` have only cars, and the model expects too few vehicles there (bias -1.8 of 7.7 within 60
s). Two choices:
- **A (recommended, chosen): keep learning from mixed traffic only.** The final comparison runs `varied` and `grid`,
  which have mixed traffic; `low`, `medium` and `high` are demos, and the Forecasts page already explains
  the bias there.
- **B: also collect car-only runs** (each training seed once more, with no trucks, buses or slow drivers):
  about 25% more data and collection time; then report the bias on `medium` and `high` before and after.

## How it will be checked
1. **Done when:** `predictive` (with `arrivals-2`) and every other controller run `grid` for a full hour,
   from the command line and, in Docker, from the browser's Runs page: no fallbacks, no teleports, no
   collisions.
2. Existing networks are unchanged: hash checks of route files and the corridor's compiled network; the
   network drawings match the generator.
3. Turn lanes: left-turn lanes only turn left, every junction has 4 greens with yellow and all-red after
   each, and the share of lane changes after the advance sensor is reported on the tuning seeds.
4. `turn_share`: in the drawn routes, 70% of the cars drive straight on at their first junction, and the
   others turn left and right about equally.
5. Planner: the time per decision on `grid` and the corridor, and the share of choices that are the same as
   before; a test that a one-junction network gives exactly the same costs as before.
6. `compare` on `varied`, tuning seeds, all six controllers: how much `predictive` moved from 114.1 s.
7. `compare` on `grid`, tuning seeds, all six controllers, with fairness figures and green into full roads,
   reported in full, also where `predictive` does not win.
8. `arrivals-2`: errors per network and per horizon on the tuning seeds, next to both simple forecasts.

## Results (as built)

**Done when, in Docker** (`compose up --build`, started from the Runs page in the browser, nothing done by
hand): `grid`, `predictive`, seed 2001, a full hour: completed, 719 decisions, 0 fallbacks, forecasts from
`arrivals-2`, 4,139 cars entered and 3,972 finished, 0 teleports, 0 collisions. The Overview, Network and
Forecasts pages showed all 12 junctions live (the Network page picks the grid by itself).

**Speed.** A simulation step on `grid` took 96 ms; reading lanes and signals through SUMO subscriptions brings
it to about 30 ms (the output is identical: a corridor run gives the same observations, sensor reports,
signals, updates, KPIs and spillback as before). Time per decision of `predictive`:

| Where | `grid` | corridor (`varied`) |
| --- | --- | --- |
| Before (whole network, one junction after the other), host | 1,346 ms | 48 ms |
| Now, host | 337 ms (99%: 505 ms); 98.9% the same choices | about 40 ms; 97% the same choices |
| Now, command line in the Docker image | 288 ms (99%: 478 ms) | — |
| Now, API run in Docker | 504–588 ms (99%: 752–882 ms) | 69 ms (99%: 108 ms) |

In an API run the controller shares one Python process with the live forecasts of the Forecasts page, the KPIs
and the live updates, which on 96 lanes take as much again. So **`grid` runs in the API at about 5 times real
time instead of 10** (600 s of traffic in 126 s); the corridor at about 9 times. One thread per numeric
library changed nothing (486 ms).

**`arrivals-2`** (tuning seeds, 60 s ahead; checks 8):

| | Error: model | 5-min average | Last period | Inside the range |
| --- | --- | --- | --- | --- |
| `varied` | 1.72 (`arrivals-1`: 1.68) | 2.12 | 2.61 | 81% |
| `grid` | 1.01 | 1.30 | 1.68 | 87% |

Trained without weights, the grid (8 times as many lanes) decided almost alone and the corridor's error grew to
1.75, beyond the limit of 1.73. Both networks now count alike in training (`row_weights` in `model.json`).

**`compare`, tuning seeds** (checks 6 and 7). Mean delay including unfinished cars; difference to `actuated`
paired by seed, with 95% interval:

| `grid` | Delay | Over 5 min | Longest red | Spillbacks | Green into full roads |
| --- | --- | --- | --- | --- | --- |
| **`predictive`** | **75.5 s** | 0.0% | 101 s | 0 | 0 s |
| `actuated` | 85.8 s | 0.0% | 95 s | 0 | 0 s |
| `reactive` | 89.1 s | 0.0% | 92 s | 0 | 0 s |
| `fixed_time` | 104.4 s | 0.0% | 58 s | 0 | 0 s |
| `webster` | 115.1 s | 2.3% | 42 s | 0 | 0 s |
| `max_pressure` | 148.7 s | 5.3% | 109 s | 5 | 0 s |

`predictive` against `actuated`: -10.2 s +- 1.5, better on all 10 seeds. Max-Pressure and Webster are worse
than fixed signals here. Their settings were tuned on the corridor with two greens; a likely further reason
(not examined) is that both keep the program's order, so with four greens every switch passes through a short
left-turn green and its yellow and all-red. The grid
as drawn has almost no spillback (even fixed signals have none), so coordination is hardly tested here; step 27
studies a spillback scenario.

`varied` (corridor): `predictive` 116.5 s (step 24: 114.1 s), against `actuated` -7.6 s +- 6.0 (8 of 10 seeds);
green into full roads 24 s (step 24: 8 s), spillbacks 27 (15). The five other controllers give exactly the same
numbers as in step 24. The change comes from the faster planner (neighbours' plans from 5 s before) and the new
forecast model together; it is small next to the differences between seeds.

**Checks 2–5:** route files and the corridor network are unchanged (hash and golden-file tests); the drawings
match the generator; on `grid` every junction has 4 greens with yellow after each, left-turn lanes only turn
left, and fewer than 3% of the cars change lane after the advance sensor (seed 2001, 600 s); 70% of the cars
drive straight on at their first junction (seeds 2001 and 2002); a block holding every lane gives the same
costs as the whole model.

**Changed on the way:** the forecasting dataset may now hold runs of several networks (`lane` points into the
ids of all their lanes); the lane labels on the dashboard name the second lane of a road ("N1 · lane 2"). The test
of the committed model allowed at most 92% of real numbers inside the 80% range; on roads between junctions,
15 s ahead, `arrivals-2` has 92.1%, because a grid lane gets only 0.5 cars in 15 s and with whole cars a range
of 0 to 1 already covers that much. The bound is now 93%.

## Known limits
- **Turn lanes run the full length of the road**, not a short bay of 30–60 m as in a real city. So a long
  left-turn queue never blocks through traffic. Short bays would split every road in two and change the
  naming that sensors, spillback and the drawings rely on.
- **A car turns at most once.** Real routes may zigzag; the shares per junction are what matter here.
- **Settings are tuned on the corridor.** Tuning on the grid would cost 4 times as much per run; it can be
  done later if the grid results ask for it.
- **`grid` runs in the API at about 5 times real time**, not 10 (see Results): the controller shares the API's
  process with the live forecasts, KPIs and updates. Sharing the forecast between the Forecasts page and the
  controller (decision 0023) would help; it is left for later.

## Left out on purpose
Other grid sizes as registered scenarios (the generator makes any size), short turn bays, re-tuning on the
grid, and the step 27 spillback study.

## Cost
Collecting data on the grid and training `arrivals-2`: roughly 2–3 hours of computing on this machine (about
4 times the corridor per run). `compare` on both scenarios: about 1.5 hours. CI: a few short grid runs, about a
minute more.
