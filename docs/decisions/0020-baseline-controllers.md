# 0020 — Baseline controllers and how they are compared

Status: **accepted** 2026-12-16 (approved by the maintainer: "Approve, build it"). No shared contract
changes. Implemented on branch `feature/baseline-controllers`; see "Implementation notes" at the end.
Covers step 22: "Build fixed-time and reactive baselines: fixed-duration signals; controller using
current queues. *Done when:* both run on the same SUMO scenarios." Includes change 8 (Webster, actuated
and Max-Pressure, "implement" on 2026-12-15).

## Context
Step 28 compares the predictive controller with others. The result means something only if the others are
as good as they can reasonably be. Only `fixed_time` exists: 30 s of green for each direction.

## What the prototype showed
45 variants outside the repository, `varied`, one hour, **training** seeds 1001-1006. Delay is the time
lost per car compared with driving freely, including cars still on the road at the end and the time cars
wait to enter the network.

| Controller | Average delay | Range over its variants |
| --- | --- | --- |
| `fixed_time`, 30/30 s | 114 s | |
| Fixed times, other lengths | 102 s (35/30) | 102-120 |
| Reactive: green for the longer queue | 113 s | 113-177 |
| Reactive: green until the queue is gone, then switch | 80 s | 80-132 |
| Max-Pressure, with a price on switching | 86 s | 86-112 |
| SUMO's actuated control | **71 s** | 71-92 |

- **Switching is expensive.** Each switch costs 5 s of yellow and all-red plus the start delay. "Green for
  the longer queue" switches as often as it may when both directions are busy, and is then worse than
  fixed signals. This naive form is therefore not used.
- **Settings matter as much as the method**, so every controller gets its own tuning (section 4).
- **Differences of a few seconds are not certain with six seeds.** For example, the reactive controller
  saves 35 s against `fixed_time`, with a 95% interval of 15 to 54 s.
- Shifting the signals against each other for a green wave did not help (107-111 s against 105 s).
- No collisions and no teleports in 234 runs.

## Proposal

### 1. Five controllers
All choose only when a green ends. They keep the scenario's limits (5 to 60 s of green), and yellow and
all-red always run in full.

| `controller_type` | Rule | What it knows |
| --- | --- | --- |
| `fixed_time` (unchanged) | 30 s each | nothing |
| `webster` | Fixed green times per junction from Webster's formula | average traffic of the scenario |
| `reactive` | Keep green until the direction's queue is gone and hardly any car passes; then switch if somebody waits | sensors, queue estimates |
| `max_pressure` | Switch when the other direction's pressure is clearly higher. Pressure: cars on the road minus cars on the roads they lead to, times how fast the lane empties | sensors, queue estimates |
| `actuated` | SUMO's built-in control: keep green while the gaps between cars are short | SUMO's own road sensors |

- **Webster's average traffic** comes from the ranges in the scenario file and the turn shares, as a
  traffic survey would give it. It never sees what a seed drew. The cycle is (1.5 L + 5) / (1 - Y), where
  L is the time lost per cycle and Y the share of capacity that is needed.
- **`actuated` runs inside SUMO.** The network is compiled with SUMO's actuated signal program, with the
  same limits. It decides every second, while our controllers decide every 5 s. That is an advantage for
  it, and the reports say so.

### 2. Code
- `traffic_simulation/baselines.py` with `webster`, `reactive`, `max_pressure` and `actuated`, registered
  like `fixed_time`. They can then be chosen in scenario files, on the command line, over the API and on
  the Runs page, without changes there.
- `NetworkInfo` also gets the movements (lane, exit, share; decision 0019) and the average traffic. Both
  are fixed facts, so the sensor-only rule holds (decision 0014).
- The chosen settings, their seeds and all tuning scores are committed as `baselines.json`.

### 3. A comparison command
`python -m traffic_simulation.compare --output <dir>` runs the chosen controllers on the same seeds. It
writes `comparison.json` and prints a table with, for each controller:
- average delay and longest wait per car, from SUMO's own trip records;
- finished cars, spillback events, collisions and teleports;
- the difference to `fixed_time` on the same seeds, with a 95% interval.

It refuses test seeds. Step 28 builds its report on it and adds the predictive controller and the test
seeds.

### 4. Tuning
- On all ten **tuning** seeds, `varied`, by the lowest average delay. Never on test seeds.
- Every controller gets a small grid, fixed here in advance:

| Controller | Settings tried |
| --- | --- |
| `webster` | average traffic times 1.0, 1.2, 1.4 or 1.6 (a margin for the peak) |
| `reactive` | queue counts as gone at 0 or 2 cars; fewer than 1, 2 or 3 cars in 5 s |
| `max_pressure` | shortest green 10, 15 or 20 s; switch at 1.3, 2 or 3 times the pressure |
| `actuated` | shortest green 5 or 10 s; longest gap 2, 3, 4 or 5 s |

- `fixed_time` stays as it is: the plain reference, identical to all earlier results.
- The predictive controller of step 23 must be tuned on the same seeds with the same measure.

## How it will be checked
1. Each rule passes hand-worked cases: when to keep, when to switch, shortest and longest green, empty
   roads, no sensor data yet.
2. Webster's green times equal a calculation by hand, and do not depend on the seed.
3. Every controller runs `low`, `medium`, `high` and `varied` in real SUMO. Every green stays inside the
   limits, every yellow and all-red runs in full, and there are no collisions.
4. All controllers get exactly the same cars at the same times for the same seed.
5. Controllers still see no exact values (the tests of decision 0014 run for each of them).
6. The delay in the comparison equals one calculated separately from SUMO's output.
7. Results of `fixed_time` stay identical.
8. A run with each controller can be started from the Runs page.
9. If a tuned controller does not beat `fixed_time`, the report says so.

## Known limits
- **The results hold for this network:** three junctions, one lane per direction, two green phases. Step 26
  repeats the tuning question for larger networks.
- **The tuning seeds are used for choosing**, so their scores look slightly too good. The fair result comes
  from the test seeds in step 28.
- **Forecasts shown next to a run** come from a model trained with fixed and random green times. How good
  they are under these controllers is measured in step 25.
- **No limit on the waiting time of a quiet road** beyond the longest green of 60 s; change 6 is decided
  before step 23. The longest wait is reported from now on.

## Left out on purpose
The predictive controller (steps 23-25), coordination between junctions (step 24), the report with test
seeds (step 28), and a comparison page on the dashboard.

## Cost
Tuning takes 270 one-hour runs, about 30 minutes with 8 processes, once. CI gets the unit tests and a few
short runs.

## Implementation notes
- **Code:** `traffic_simulation/baselines.py` (the four controllers), `compare.py`, `tune.py` and
  `baselines.json` (settings, seeds, all scores). `ControllerConfig.settings` replaces the tuned values
  for one run. Every run's `metadata.json` says under `controller_settings` what it ran with.
- **`NetworkInfo`** gained `signals` (phases and movements) and `average_vph`. The average comes from the
  scenario file; a test shows that the seed does not change it.

**Chosen settings**, from the 27 combinations of section 4, 280 runs including `fixed_time`:

| Controller | Settings | Average delay over its grid |
| --- | --- | --- |
| `webster` | average traffic times 1.0: 30/24 s at J1 and J3, 19/21 s at J2 | 164-173 s |
| `reactive` | queue gone at 0 cars, fewer than 2 cars in 5 s | 133-177 s |
| `max_pressure` | shortest green 15 s, switch at 2 times the pressure | 137-149 s |
| `actuated` | shortest green 10 s, longest gap 3 s | 124-153 s |

**Result on the ten tuning seeds**, `varied`, one hour. Changes are per seed, with a 95% interval:

| Controller | Average delay | Change to `fixed_time` | Better on | Longest wait | Spillbacks between junctions |
| --- | --- | --- | --- | --- | --- |
| `actuated` | **124 s** | -45 s (±13) | 10 of 10 | 1215 s | 52 |
| `reactive` | 133 s | -36 s (±12) | 10 of 10 | 1151 s | 71 |
| `max_pressure` | 137 s | -32 s (±12) | 10 of 10 | 1236 s | 33 |
| `webster` | 164 s | -5 s (±10) | 6 of 10 | 1425 s | 62 |
| `fixed_time` | 169 s | | | 1299 s | 172 |

**`low`, `medium` and `high`** with the same settings, ten tuning seeds, 600 s, average delay:

| Controller | `low` | `medium` | `high` |
| --- | --- | --- | --- |
| `actuated` | **22.6 s** | 140.3 s | 224.4 s |
| `reactive` | 25.5 s | 139.9 s | 221.4 s |
| `max_pressure` | 31.3 s | **137.4 s** | **215.1 s** |
| `webster` | 28.6 s | 141.8 s | 218.6 s |
| `fixed_time` | 34.5 s | 144.4 s | 221.8 s |

No collisions and no teleports in any of these runs.

**What this means for the predictive controller**
- **There is no single strongest opponent.** `actuated` is best in light and changing traffic,
  `max_pressure` in overloaded traffic. The predictive controller has to be compared with all of them.
- **In overload, all controllers are close together:** 10 s apart on `high`. More cars arrive than any
  signal can serve, so no controller can gain much there.

**Not beaten, or not clearly**
- On `varied`, `webster` is not clearly better than `fixed_time`: the interval includes zero.
- On `high`, `actuated` and `reactive` are not better than `fixed_time`.
- `webster` was best at the lowest factor of its grid. The grid was not extended afterwards. Factors below
  1.0 would plan for less than the average traffic, and shorter fixed times were worse in the prototype.

**Changes to the design**
- `tune.py` is a command of its own, so that the tuning can be repeated exactly.
- `comparison.json` also has the average number of stops per car.
- **Fixed on the way:** when a run was stopped, a client could get the last live message shortly before it
  was in `updates.jsonl` (decision 0007 promises the file first). The API now saves every message before
  it sends it.

**Checked in the browser:** all four new controllers were started from the Runs page and ran to the end.
The Overview's "s left" shows the time until a controller's next decision, because it may keep the green
longer.

**Results of `fixed_time` are unchanged:** observations, sensor data, signals, live updates, KPIs,
spillback and summary of `low`, `medium`, `high` (seed 42) and `varied` (seed 1001) are identical to
`main`.
