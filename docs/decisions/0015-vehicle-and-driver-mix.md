# 0015 — Vehicle and driver mix

Status: **accepted** 2026-12-14 (approved by the maintainer: "Approve, build it"). The
maintainer had chosen "implement" for change 10. Implemented on branch `feature/vehicle-mix`; see
"Implementation notes" at the end, which also move a sensor of decision 0014. No shared contract
changes. Extends the scenario format of decision 0012.

## Context
Every vehicle is the same 5 m car with the same driving style. Longer and slower vehicles lower
road capacity, so cars-only results look better than mixed traffic would. This has to be settled
before step 18, because it changes the training data.

## Proposal

### 1. Vehicle types
Defined in code (`traffic_simulation/vehicles.py`); `car` is today's type, unchanged.

| Type | Length | Gap when standing | Acceleration | Braking | Time gap | `sigma` | Speed factor | Top speed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `car` | 5 m | 2.5 m | 2.6 m/s² | 4.5 m/s² | 1.0 s | 0.5 | SUMO default | 13.89 m/s |
| `truck` | 12 m | 2.5 m | 1.3 | 4.0 | 1.0 s | 0.5 | SUMO default | 13.89 |
| `bus` | 12 m | 2.5 m | 1.2 | 4.0 | 1.0 s | 0.5 | SUMO default | 13.89 |
| `cautious` (car) | 5 m | 3.5 m | 2.0 | 4.5 | 1.4 s | 0.7 | about 0.9 | 13.89 |
| `quick` (car) | 5 m | 2.0 m | 3.0 | 4.5 | 1.0 s | 0.3 | about 1.1 | 16 |

`sigma` is SUMO's driver imperfection. The speed factor multiplies the speed limit and differs
per driver (standard deviation 0.1). Buses drive like long, slow vehicles; they have no stops.

**Safety check:** a time gap shorter than the simulation step is rejected. In a first try, a
`quick` driver with 0.8 s at a 1 s step led to thousands of collisions; with 1.0 s there were none.

### 2. The mix is set in the scenario file
Format `traffic-ai/scenario@3` is `@2` plus an optional section. Files in `@1` and `@2` stay valid.

```yaml
demand:
  profile: ...                # as in decision 0012
  vehicle_shares:             # one draw per run and type; all other vehicles are `car`
    truck: [0.04, 0.12]
    bus: [0.01, 0.03]
    cautious: [0.1, 0.3]
    quick: [0.1, 0.3]
```

The upper ends must not add up to more than 1, and unknown types are rejected. The
section needs a `profile` next to it; without the section, every vehicle is a `car`.

### 3. Drawing
The shares and each vehicle's type come from their own random streams. Arrival times, routes,
peak, surges and incidents of a seed therefore stay exactly as they are today; only the types
change. The broken-down car of an incident stays a `car`. `demand.json` also records the drawn
shares and how many vehicles of each type were generated.

### 4. Which scenarios change
Only `varied`. `low`, `medium` and `high` keep byte-identical route files. There is no separate
cars-only version of `varied`: nothing has been trained on it yet, and two versions would invite
mixing them up.

### 5. What "storage" means now
Road storage and the "blocked" limit in decision 0013 stay at 7.5 m per vehicle and now mean
**car lengths**. The code currently takes the spacing of the first vehicle type by name, which
would become `bus`; it will take `car` explicitly. Queue extent stays exact, because it uses each
vehicle's own length. Congestion colours (0011) keep counting vehicles.

## Measurements
Prototype, not in the repository; one-hour `varied` runs with fixed-time signals, identical
arrivals with and without the mix. No test seed was used.

| | Training seeds 1001–1010 | | Tuning seeds 2001–2010 | |
| --- | --- | --- | --- | --- |
| | cars only | **mix** | cars only | **mix** |
| Mean delay | 25.2 s | **30.2 s** | 32.8 s | **36.9 s** |
| Time congested | 17% | **23%** | 33% | **35%** |
| Spillback events between junctions | 88 | **168** | 99 | **179** |
| Runs with such spillback | 8 of 10 | **9 of 10** | 4 of 10 | **7 of 10** |
| Queue estimate error, all | 0.50 | **0.80** | 0.86 | **1.19** |
| Queue estimate error, true queue 8+ | 2.85 | **3.52** | 4.42 | **4.59** |
| Collisions, teleports | 0 | **0** | 0 | **0** |

- Delay rises in all 20 runs, by 1% to 53%.
- The runs still cover free flow, build-up and congestion: the share of congested time ranges
  from 3% to 61% per run.
- Run time is unchanged within noise (about 44 s per run with five in parallel).

Queue estimate errors are in vehicles and leave out lanes with an incident.

## Consequences
- **Older `varied` results no longer reproduce.** The figures in decisions 0012 and 0014 were
  measured with cars only. The final code's figures will be recorded here.
- **The shares are assumptions**, not counts from a real road. The README must say so (step 30).
- **Sensors cannot tell vehicle types apart** and count a truck as one vehicle. The queue
  estimator keeps its settings from decision 0014; its larger error is reported, not hidden.
- **SUMO's ranking of controllers may still depend on its car-following model** (change 11,
  undecided).

## Left out on purpose
Bus stops and bus priority, motorcycles, pedestrians and bicycles, and different shares per
entry or time of day.

## How it will be checked
1. Same seed, same file and same SUMO results; `low`, `medium` and `high` unchanged by hash.
2. Departure times and routes of `varied` equal those of the cars-only version for every training
   seed.
3. The drawn shares stay in range, and the types in the route file match them statistically.
4. Invalid shares, unknown types and too-short time gaps are rejected.
5. Real SUMO runs with the mix have no collisions or teleports, sensors still equal SUMO's own
   detector statistics, and queue extent still equals the one recomputed from SUMO's FCD file.
6. The table above is repeated with the final code.

## Implementation notes
- **Code:** `traffic_simulation/vehicles.py` (types, shares, checks), `scenario.py` (format `@3`),
  `scenarios/varied.yaml`. Tests: `services/simulation/tests/test_vehicles.py`.
- **The `advance` sensor moved from 10 m to 15 m** after the start of the lane (amends decision
  0014). SUMO inserts a vehicle with its back at the start of the road, so a 12 m truck appeared on
  top of a sensor at 10 m, and occupancy differed from SUMO's own statistics in 3 of 240
  one-minute intervals. At 15 m all of them match. A test requires every vehicle type to be shorter
  than this distance.
- **Arrivals are unchanged:** without the mix, the route file of seed 1001 is byte-identical to the
  one from before this change, and for all 30 training seeds only the types differ.
- `demand.json` is now `traffic-ai/demand@2`: it adds `vehicle_shares` and `vehicles_by_type`.

**Final figures** (same seeds and setup as above; the random draws differ from the prototype's):

| | Training seeds | | Tuning seeds | |
| --- | --- | --- | --- | --- |
| | cars only | **mix** | cars only | **mix** |
| Mean delay | 25.2 s | **32.4 s** | 32.8 s | **36.6 s** |
| Time congested, mean (range) | 17% (2–40) | **24%** (4–43) | 33% (0–59) | **34%** (2–62) |
| Spillback events between junctions | 88 | **213** | 99 | **172** |
| Runs with such spillback | 8 of 10 | **9 of 10** | 4 of 10 | **7 of 10** |
| Collisions, teleports | 0 | **0** | 0 | **0** |

Delay rises in 19 of the 20 runs; seed 2001 drops from 51.9 s to 50.9 s.

**Queue estimate error** on the tuning seeds with the sensor at 15 m, as mean absolute error (bias)
in vehicles. These replace the figures in decision 0014, and leave out only the minutes around an
incident:

| True queue | Cars only | **Mix** |
| --- | --- | --- |
| All | 0.85 (+0.55) | **1.15** (+0.78) |
| 0–7 | 0.35 (+0.15) | **0.57** (+0.33) |
| 8–15 | 3.98 (+3.13) | **4.61** (+3.41) |
| 16+ | 4.69 (+3.50) | **4.18** (+3.24) |
| Around an incident | 6.99 (−3.92) | **6.00** (−2.54) |
| Vehicles on the lane, all | 0.29 (−0.29) | **0.34** (−0.32) |
| Vehicles on the lane, true queue 16+ | 1.37 (−1.37) | **1.31** (−1.30) |
