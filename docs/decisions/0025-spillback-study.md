# 0025 — Network-wide coordination under spillback

Status: **accepted** 2026-12-21 (approved by the maintainer, with choice B in section 6: one scenario,
`grid-jam`). No shared contract changes.
Covers step 27: "Test network-wide coordination: does congestion propagate, how does the controller respond.
*Done when:* controller evaluated under at least one spillback scenario." No undecided change is due at this
step (changes 7 and 11 are due before step 28).

## Context
Step 26 found that the `grid` scenario has almost no spillback: with fixed signals no road between junctions
ever fills up, so coordination is hardly tested there (decision 0024). `compare` counts spillback events and
green given into full roads, but nothing says whether a jam *spreads*: whether a full road makes the roads
before it fill up too, junction after junction.

## What was measured (prototype, on this machine)
The `grid` scenario with more traffic: everything as in `grid` (network, turn lanes, peak, surges, incidents,
vehicle mix), only the base rate per entry is higher. Two tuning seeds (2001, 2002), one hour each, so the
numbers below are an illustration, not a result. "Spillbacks" are events on roads between junctions (decision
0013); "blocked" is how long such roads were full, in lane-seconds per hour; "entries blocked" the same for the
roads where cars enter (cars then wait outside the network, and that wait counts as delay); "passed on" counts
spillbacks that started on a road into a junction while a road beyond that junction was already full; "chain"
is the longest run of roads that filled one after the other in this way.

| Base rate per entry (`grid`: 100–300) | Spillbacks | Chain | Finished trips |
| --- | --- | --- | --- |
| 200–400 cars per hour | 1–3 | 1–2 | 94–97% |
| **300–500** | 12–75 | 2–4 | 67–92% |
| **400–600** | 25–122 | 2–16 | 58–87% |

At 200–400 the grid still copes; at 300–500 roads between junctions fill up in the peak; at 400–600 the grid
is overloaded for most of the hour. Mean of the two seeds:

| 300–500 per entry | Delay | Finished | Spillbacks | Blocked | Entries blocked | Passed on | Chain |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `predictive` | 202 s | 90.1% | 13 | 88 s | 3,665 s | 4 | 3 |
| `actuated` | 206 s | 90.3% | 33 | 576 s | 3,824 s | 9 | 4 |
| `reactive` | 206 s | 90.4% | 36 | 754 s | 3,673 s | 8 | 3 |
| `webster` | 219 s | 88.6% | 20 | 196 s | 4,218 s | 12 | 2 |
| `fixed_time` | 243 s | 87.0% | 37 | 299 s | 4,336 s | 27 | 3 |
| `max_pressure` | 500 s | 69.7% | 72 | 920 s | 10,020 s | 45 | 4 |

| 400–600 per entry | Delay | Finished | Spillbacks | Blocked | Entries blocked | Passed on | Chain |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `webster` | 281 s | 84.4% | 51 | 701 s | 6,542 s | 16 | 3 |
| `predictive` | 287 s | 82.9% | 31 | 257 s | 6,696 s | 9 | 2 |
| `reactive` | 332 s | 74.0% | 89 | 7,233 s | 8,746 s | 90 | 10 |
| `fixed_time` | 348 s | 77.9% | 95 | 1,085 s | 7,332 s | 74 | 5 |
| `actuated` | 352 s | 71.3% | 90 | 10,646 s | 9,306 s | 99 | 16 |
| `max_pressure` | 661 s | 59.8% | 120 | 2,368 s | 15,212 s | 103 | 6 |

What this shows so far:
- **Congestion does propagate.** In overload, with `actuated` and `reactive` a full road makes the roads before
  it fill up, and those the roads before them: up to 16 roads in a row (`actuated`, seed 2001), and roads
  between junctions are full for about 3 hours per hour (lane-seconds). Both extend a green as long as cars
  wait, also into a full road (`actuated`: about 3 hours of green into full roads per hour, in lane-seconds).
- **`predictive` keeps jams local**: the fewest spillbacks, the least blocked time, chains of at most 3, on
  both levels. That is step 24's rule at work (it gives no green into a full road).
- **It does not win on delay there.** At 300–500 it is level with `actuated` and `reactive` (202 against
  206 s); at 400–600 `webster` is as good (281 against 287 s). Most of the delay is cars waiting to enter
  the network, which no controller can avoid once the junctions run at capacity.
- Decisions: 719 per hour, no fallbacks, forecasts from `arrivals-2`; 460–500 ms per decision (99%: 750–800 ms),
  measured with 8 runs side by side, so not comparable with step 26's 337 ms measured alone.

**The forecast on traffic it never saw** (`arrivals-2` was trained on `grid` at 100–300). Every tuning seed,
fixed signals and random greens, as in its own scores (decision 0017); error in cars, 60 s ahead:

| Scenario | Model | 5-min average | Last minute | Inside the 80% range |
| --- | --- | --- | --- | --- |
| `grid` (decision 0024) | 1.01 | 1.30 | 1.68 | 87% |
| 300–500 per entry | 1.49 | 1.95 | 2.59 | 83% (8% below, 9% above) |
| 400–600 per entry | 1.61 | 2.08 | 2.77 | 80% (9% below, 10% above) |

The model stays clearly better than both simple forecasts and is not biased on the whole; on entry roads it
expects too few cars more often (19% above the range at 400–600) and on long queues its range is too narrow
(68% inside).

## Decisions
1. **The spillback scenario `grid-jam`.** A new registered scenario on the `grid` network, identical to `grid`
   except the base rate per entry: 400-600 cars per hour instead of 100-300 (format `traffic-ai/scenario@4`, no
   new options). Chosen in section 6.
   The Network page draws them already (it picks the drawing by lane names); the Runs page lists them.
2. **How a jam spreads, measured in every comparison.** A new module `traffic_simulation/spread.py` (evaluation
   only; no controller sees it) reads the spillback events (decision 0013) and the network's movements
   (`signal_facts`): a spillback on a lane is **passed on** when it starts while a road that this lane feeds
   (one of its own turns, past the junction) is already full. Stricter than the prototype, which counted any
   road into that junction. A **chain** is a run of such hand-offs; its length is the number of roads.
   `compare` (format `traffic-ai/comparison@5`) adds per controller: blocked time on roads between junctions
   and on entry roads (lane-seconds per hour), passed-on spillbacks, and the longest chain. Everything it
   reported before stays, with the same numbers.
3. **No retraining.** `arrivals-2` stays; its scores on `grid-jam` are the ones above (the prototype file
   differs from `grid-jam.yaml` only in its id and comments, and the seed alone decides the traffic).
4. **No controller change in this step.** Step 27 tests; if the study shows a failure of `predictive` that
   needs a fix, I report it and ask before changing anything. Max-Pressure and Webster keep the settings tuned
   on the corridor, as in step 26.

## Done when (checks)
1. `compare` on the ten tuning seeds of `grid-jam`, all six controllers: delay with 95% interval,
   paired differences, finished trips, the new spread measures, fallbacks, teleports and collisions.
2. Spread measures checked by hand-made tests: a jam passed along three roads gives a chain of 3; a full road
   that a lane does not feed passes nothing on; an open event at the end of a run counts.
3. `varied` and `grid` comparisons give the same numbers as in step 26 (only new fields).
4. In Docker, started from the browser: `predictive` on `grid-jam` (seed 2001, a full hour), no
   fallbacks, no teleports, no collisions.
5. CI replay (Docker and Node jobs) passes.

## 6. Choice for the maintainer
- **A (recommended): two scenarios.** `grid-busy` (300–500 per entry: roads fill up in the peak; does a
  controller *cause* spillback it could avoid?) and `grid-jam` (400–600: overload; does it *stop* a jam from
  spreading?). They answer different questions, and the prototype shows different winners. Cost: about
  30 minutes of `compare` per scenario now, and about an hour each in step 28 (20 test seeds).
- **B: one scenario,** `grid-jam` (400–600). Half the run time; the "busy but serviceable" case is then not
  covered.

**Chosen: B** (maintainer, 2026-12-21). The busy level (300-500) stays only in the prototype table above.

## Results (as built)
**`compare` on `grid-jam`, the ten tuning seeds, all six controllers** (check 1). Mean delay including unfinished
cars and the time spent waiting to enter, with its 95% interval over seeds; blocked times in lane-seconds per hour;
"passed on" added up over the ten runs; "chain" the longest in any run:

| `grid-jam` | Delay | Over 5 min | Finished | Spillbacks | Green into full roads | Blocked | Entries blocked | Passed on | Chain |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `webster` | 234.1 s ± 44.6 | 19.7% | 88.9% | 273 | 307 s | 321 s | 5,025 s | 36 | 2 |
| `predictive` | 239.3 s ± 52.5 | 21.8% | 87.4% | **187** | **104 s** | **134 s** | 5,506 s | **16** | **2** |
| `reactive` | 256.8 s ± 58.9 | 22.7% | 84.6% | 605 | 3,118 s | 2,913 s | 6,043 s | 247 | 12 |
| `actuated` | 265.9 s ± 64.7 | 23.8% | 83.4% | 650 | 3,918 s | 3,795 s | 6,436 s | 292 | 12 |
| `fixed_time` | 301.4 s ± 61.5 | 28.1% | 83.0% | 645 | 305 s | 625 s | 6,290 s | 136 | 3 |
| `max_pressure` | 618.0 s ± 60.3 | 63.4% | 64.6% | 1,076 | 1,449 s | 1,817 s | 14,486 s | 442 | 3 |

Paired by seed (the same cars on both sides), `predictive` against:
- `webster`: +5.2 s ± 9.4, better on 2 of 10 seeds. **`webster` is as good or slightly better on delay here.**
- `actuated`: -26.6 s ± 18.3, better on 9 of 10.
- `reactive`: -17.6 s ± 14.5, better on 8 of 10.

**Does congestion propagate?** Yes, depending on the controller. With `actuated` a jam was passed on over 6 to 12
roads in a row on 5 of the 10 seeds, with `reactive` over 6 to 12 on 4 of them; both give green as long as cars
wait, also into a full road (about an hour of green into full roads per hour, in lane-seconds), and roads between
junctions are full for about as long. With fixed signals and `webster` jams spread less (chains of 3 and 2):
their greens end on time whatever the queue. **`predictive` keeps jams local on every seed** (chain at most 2,
the fewest spillbacks, passed-on spillbacks and blocked time of all six), because it gives no green into a road
that is full (decision 0022). That does not make it the best on delay: most delay is cars waiting outside the
network (entry roads full 1.4 to 1.8 hours per hour, in lane-seconds, for every controller except Max-Pressure), which no controller
avoids once the junctions run at capacity, and there `webster`'s long fixed greens lose less time to switching.

**Max-Pressure** collapses (618 s, 35% of the cars never finish): with four greens it switches through short
left-turn greens, and its settings come from the corridor (decision 0024).

**A collision with `actuated`** (seed 2009, at 2,700 s): two vehicles, one teleport. A car had just squeezed
into the full road J4->J3 with its back still at the junction; the cautious driver behind came 5 cm too close at
1.5 m/s, and SUMO moved the first car on the spot (that is the teleport). SUMO's own controller and car
following, not ours; no other controller had a collision or a teleport.

**Unchanged** (check 3): the figures `compare` reported before are identical to those of `main` on four runs
(`varied` with `fixed_time` and `predictive`, `grid` with `predictive` and `max_pressure`, seed 2001, 600 s),
only the new fields are added. The full `varied` and `grid` comparisons were not run again.

**Tests** (check 2): `test_spread.py` checks by hand a jam passed along three roads (chain 3), a full road the lane
does not feed (nothing passed on), starts at the same moment or after the road beyond cleared (nothing passed on),
a spillback still open at the end, and in SUMO that `grid-jam` (seed 2001, 15 min, `actuated`) passes jams on.

**In Docker, started from the browser** (check 4): `grid-jam`, `predictive`, seed 2001, a full hour: completed,
719 decisions, 0 fallbacks, forecasts from `arrivals-2`, 0 teleports, 0 collisions; 8,432 cars departed and 7,488
finished, and 37 spillbacks between junctions, the same as the command-line run of that seed. A decision took
725 ms on average (99%: 955 ms; `grid`: 588 ms), so the hour played in 953 s, 3.8 times real time (`grid`: about
5). The Runs page offers `grid-jam`; during a run the Overview shows 12 junctions and the Network page picks the
grid drawing by itself.

## Known limits
- The scenarios are made heavier by raising demand only; real spillback often comes from a bottleneck (lane
  closure, a narrow exit). The incidents of `varied` (0–1 per hour, 2–5 minutes) stay in.
- Cars wait outside the network when an entry is full; that time is delay (as everywhere since step 22), and in
  overload it dominates the averages.
- The forecast was never trained on this much traffic; it is measured, not retrained.
- `webster` matches `predictive` on delay in overload; `predictive` only wins on how far jams spread.
- In an API run a `grid-jam` decision takes about 0.7 s, so it plays at about 3.8 times real time.
- One collision with `actuated` (SUMO's car following at a full junction exit), reported above.
- The full `varied` and `grid` comparisons were not repeated; the unchanged figures were checked on four runs.

## Cost
Scenarios and spread measures: small (two YAML files, one module, `compare` columns, tests). Run time:
comparisons about 1 hour (A) or 30 minutes (B); forecast check about 30 minutes; Docker check and CI replay as
usual.
