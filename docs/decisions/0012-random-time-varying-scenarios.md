# 0012 — Random, time-varying scenarios and the train/test seed split

Status: **accepted** 2026-12-14 (approved by the maintainer: "approve 0012, build it").
Implemented on branch `feature/random-scenarios`; see "Implementation notes" at the end.
No shared contract changes. Since decision 0015 `varied` also draws a vehicle mix, so the traffic
figures below (cars only) no longer reproduce; arrivals, peaks, surges and incidents do.

## Context
Every scenario today has one constant arrival rate for every entry (`write_routes`). There is
nothing to forecast in that beyond its mean, so steps 18-20 and predictive control could not
beat a moving average or reactive control. Plan step 16a: "*Done when:* the generator produces
reproducible, varied scenarios from a seed, demand rates visibly vary over time in a run
(checked in a test against the generated route file), and the train/test seed split is defined
in one place."

## Proposal

### 1. Scenario format `traffic-ai/scenario@2`
`demand` holds either `vehicles_per_hour_per_entry` (as today) or `profile`. `@1` files stay
valid, and `low`, `medium` and `high` are not touched: their route files stay byte-identical.

One new registered scenario, `varied`, on the same corridor. The file holds the **ranges**; the
run's seed draws the values.

```yaml
format: traffic-ai/scenario@2
id: varied
duration_s: 3600
seed: 1001
demand:
  profile:
    base_vph_per_entry: [100, 300]     # one draw per entry
    peak:
      factor: [1.5, 2.5]               # multiplies every entry's base at the peak's centre
      centre_fraction: [0.3, 0.7]      # of the run's duration
      width_s: [600, 1500]             # start to end of the peak
    surges:
      count: [0, 3]
      factor: [1.5, 3.0]               # multiplies one random entry's rate
      start_fraction: [0.0, 0.9]
      duration_s: [60, 180]
    incidents:
      count: [0, 1]
      start_fraction: [0.1, 0.8]
      duration_s: [120, 300]
      position_fraction: [0.3, 0.7]    # along a random road leading into a signal
```

All draws are uniform; counts include both ends. Parsing is strict, as in `@1`.

### 2. How demand is generated
- **Rate** of entry e at time t: base(e) × peak(t) × surge(e, t). The peak rises and falls
  smoothly (raised cosine). Overlapping surges on one entry use the larger factor.
- **Arrivals** are a Poisson process with that rate (thinning). Routes are chosen as today.
- **Separate random streams** per part (base, peak, surges, incidents, each entry's arrivals),
  derived from the seed. Changing one part later does not reshuffle the others.

### 3. Incidents
An incident is a broken-down car: a vehicle inserted on the road that stops for the drawn
duration, then drives on. It lives in the route file, so it is reproducible and needs no
TraCI command. The corridor has one lane per direction, so it blocks the whole direction.

### 4. What each run records
`demand.json` in the run directory: the seed, its split, every drawn value, and the expected
rate per entry and minute. It exists to check and explain runs. It must **never** be a
forecasting feature, because it contains the future.

### 5. Seed split, in one place
`traffic_simulation/seeds.py`:

| Split | Seeds | Use |
| --- | --- | --- |
| train | 1001–1030 (30) | fitting models |
| tuning | 2001–2010 (10) | model selection, controller parameters |
| test | 9001–9020 (20) | final results only |

`split_of(seed)` returns the split or `unassigned` (e.g. 42). Tests check that the splits do
not overlap. Training code (steps 18-19) takes its seeds from this module only.

## Why these ranges
Prototype, not in the repository: three candidates, seeds 1–8, 3600 s, real SUMO, fixed-time
signals. "Level" is the longest lane queue in the network, on decision 0011's scale. These
seeds are in no split.

| Base (veh/h) × peak | Time green | Time red | Runs with spillback between junctions | Runs at a queue of 5 or less at the end |
| --- | --- | --- | --- | --- |
| 100–250 × 1.3–1.8 | 56–85% | 0–14% | 1 of 8 | 7 of 8 |
| **100–300 × 1.5–2.5** | **17–67%** | **3–51%** | **5 of 8** | **3 of 8** |
| 150–400 × 1.5–2.5 | 5–24% | 52–82% | 8 of 8 | 0 of 8 |

The end queue is the mean over the last 120 s. The first candidate hardly congests, so
controllers would look alike. The third is jammed most of the hour, where no controller can
do much. The middle one covers free flow, build-up, spillback and (in some runs) recovery.

One run took about 1 minute with six in parallel, so all 60 seeds take roughly 10–15 minutes
per controller.

## Consequences
- **Contracts:** `ScenarioCatalog` needs one `demand_vph_per_entry`. `varied` reports the middle
  of its base range (200), and its description says that demand varies. `SimulationRun` already
  records scenario and seed.
- **Browser:** `varied` appears in the run form automatically. An API run with a shorter
  duration keeps the peak inside the run, because positions are fractions of the duration.
- **Incidents affect measures.** The broken-down car counts as one halted vehicle in queue and
  delay. Queue extent (decision 0013) reaches from the stop line to the last stopped car, so it
  includes the empty road ahead of the incident and overstates how full that road is. Incident
  vehicles get ids starting with `incident`, so evaluation can separate them.
- **Incident start is approximate** by a few seconds when traffic is in the way (1–5 s in the
  prototype), and later if a queue covers the spot.

## Left out on purpose
Trucks and driver variety (optional in the plan). They change road capacity and the 7.5 m
storage assumption of decision 0013, and the ranges above were measured without them. They can
be added later without reshuffling existing draws.

## How it will be checked
1. Same seed and config give a byte-identical route file and identical SUMO results; different
   seeds differ; `low`/`medium`/`high` route files are unchanged.
2. From the generated route file: arrivals per minute follow the expected rate and are clearly
   higher in the peak than outside it, while `medium` shows no such variation.
3. Drawn values stay within their ranges over many seeds.
4. In real SUMO, an incident blocks its road for the drawn duration.

## Implementation notes
- **Code:** `traffic_simulation/demand.py` (ranges, drawing, arrivals, `demand.json`),
  `seeds.py` (the split), `scenarios/varied.yaml`. Tests: `services/simulation/tests/test_demand.py`.
- **`demand.json` is written for every scenario**, with `peak` null and no surges or incidents
  for constant demand, so later code reads one format.
- **`position_fraction`** is a fraction of the distance between the road's two nodes, and the
  ranges must lie within 0.1–0.9 because SUMO's lanes stop short of the junctions.
- **Platforms:** fixed hashes of the route files run on Windows and in the Linux image. The
  hashes for `low`, `medium` and `high` were taken before this change.
- **Checked on the first ten training seeds** (CLI, 3600 s, fixed-time signals). Free flow
  36–74% of the time, congested 2–40%, spillback between junctions in 8 of 10 runs, a final
  queue of 5 or less in 3 of 10, an incident in 4 of 10, no teleports or collisions. Ten runs
  took 2 minutes with five in parallel. A run directory is about 36 MB, so 60 runs need about
  2 GB.
