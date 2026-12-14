# 0014 — Sensor-only data for controllers and ML

Status: **accepted** 2026-12-14 (approved by the maintainer: "Approve, build it"), including the
**new shared contract** `DetectorObservation` 1.0.0. The maintainer had chosen "implement" for
step 17a (change 2), with the second sensor near the start of the lane. Amends decision 0002
(`Snapshot`). Implemented on branch `feature/sensor-data`; see "Implementation notes" at the end.
**Amended by decision 0015:** the `advance` sensor is now 15 m after the start of the lane, not
10 m, because trucks are longer than 10 m. The current error figures are in that record.

## Context
`Snapshot.lanes` hands controllers SUMO's exact lane state: vehicle ids, halted vehicles, queue
extent, waiting time. No real intersection has that, so results based on it would be results
"with perfect information". No controller reads the field yet (`fixed_time` ignores it), and
steps 18-25 are not built, so changing it now breaks nothing.

## Proposal

### 1. Two sensors per incoming lane
Induction loops (SUMO E1), generated from the compiled network:

| Sensor | Position | Purpose |
| --- | --- | --- |
| `stop` | 5 m before the stop line | cars leaving; is a car waiting? |
| `advance` | 10 m after the start of the lane | cars arriving |

- **Why not 100 m before the stop line**, as the plan first suggested: that covers about 13
  queued cars, while "congested" starts at 16. See the measurements below.
- **Why 5 m and not right at the line:** a left-turning car can wait inside the junction with
  its back over the line. The next car then stops 3.5 m before the line. A sensor 2 m before the
  line saw nothing for up to 20 s of green while cars were queued; at 5 m it sees both cases.
- Lanes must be at least 30 m long.

### 2. What a sensor reports
Every 5 s of simulated time (rounded up to whole steps), per sensor:

| Field | Meaning |
| --- | --- |
| `vehicle_count` | vehicles whose back has passed the sensor in the interval |
| `occupancy_percent` | share of the interval the sensor was covered, 0–100 |
| `mean_speed_mps` | mean speed of the counted vehicles; null if none passed |

Vehicle ids and lengths never leave the SUMO backend.

### 3. What a controller gets
`Snapshot.lanes` is removed. Instead:
- `Snapshot.sensors`: the latest complete report of both sensors, per lane;
- `Snapshot.queues`: the queue estimate per lane (section 4);
- unchanged: simulation time, signal states and timing, lane-to-intersection map.

`NetworkInfo` gains static facts only: lane lengths and sensor positions. Not available: exact
queues, ids, positions, waiting times, the drawn demand (`demand.json`) and the seed.

### 4. Queue estimate
From sensor reports and signal states only, per lane:
- **Vehicles on the lane** = counted in at `advance` − counted out at `stop`.
- **Queue** = those of them that should have reached the queue by now (10 m/s approach speed,
  7.5 m per queued car) and have not started moving since green (one car every 1.2 s).
- **Blocked exit:** green, but the stop sensor has been covered for 10 s with nobody leaving:
  the cars are treated as standing again.
- **Reset:** if the stop sensor is clear for 10 s on green, the queue is set to zero. This
  removes counting errors. A shorter time is harmful with a badly placed sensor (see above).

### 5. New contract `DetectorObservation` 1.0.0
Every run writes `detectors.jsonl`, one row per sensor and interval. Step 18 (forecasting
module) will read it, so it crosses a module boundary and needs a contract.

| Field | Type |
| --- | --- |
| `schema_version` | const `1.0.0` |
| `run_id` | UUID |
| `detector_id` | string, `<lane_id>:<position>`, e.g. `J1_J2_0:advance` |
| `lane_id`, `intersection_id` | string |
| `position` | `stop` or `advance` |
| `simulation_time_s` | number > 0, end of the interval |
| `interval_s` | number > 0 |
| `vehicle_count` | integer ≥ 0 |
| `occupancy_percent` | number 0–100 |
| `mean_speed_mps` | number ≥ 0, or null |

Domain rules: `detector_id` matches `lane_id` and `position`; speed is null exactly when the
count is 0. Unknown fields are rejected. **Producer:** simulation (CLI and API runs).
**Consumer:** forecasting, from step 18. It is a new schema with a fixture, so no existing
contract, database table, API route or live message changes.

### 6. What stays on exact data
KPIs (14), congestion colours (16), spillback (17), `TrafficObservation` and the dashboard are
for evaluation and display, and do not change. Nothing on the dashboard shows estimates yet.
`docs/interfaces.md` will say that forecasting reads `DetectorObservation`, no longer
`TrafficObservation`.

## Measurements
Prototype, not in the repository; real SUMO, fixed-time signals, one-hour `varied` runs. Settings
were chosen on five training seeds and scored on the ten tuning seeds (2001–2010). No test seed
was used. "True" is SUMO's exact value. Errors are in vehicles, as mean absolute error (bias).

**Vehicles on the lane** (417,600 lane-seconds, lanes with an incident left out):

| Advance sensor | All | When 16 or more cars are queued |
| --- | --- | --- |
| **10 m after the lane start (proposed)** | **0.19** (−0.19) | **0.93** (−0.93) |
| 100 m before the stop line | 2.68 (−2.68) | 16.63 (−16.63) |

**Queue estimate** every 5 s, by true queue, without the minutes around an incident:

| Advance sensor | All | 0–7 | 8–15 | 16+ |
| --- | --- | --- | --- | --- |
| **10 m after the lane start (proposed)** | **0.88** (+0.57) | 0.37 (+0.14) | 4.09 (+3.29) | **4.87** (+3.89) |
| 100 m before the stop line | 1.03 (−0.68) | 0.23 (+0.10) | 2.90 (−1.95) | 11.03 (−11.03) |

The 100 m position is better for short and medium queues and fails for long ones, where control
decisions matter most.

**Other checks**
- Sensor counts equal SUMO's own detector output in all 34,560 one-minute intervals (17 runs).
- Adding sensors does not change the traffic: 43,200 observations of seed 1001 are identical
  with and without them.
- With 3% of cars missed at random, the error is 1.09 with the reset and 1.74 without it.

## Known limits
- **Queues of 8 or more are overestimated by 3–4 cars.** In stop-and-go traffic the estimate
  includes cars that are creeping, while the true value counts only cars standing still. In
  `medium` and `high`, which are jammed throughout, the overall error is 5.5 and 6.4.
- **Incidents:** cars queued behind a broken-down car are underestimated (error 7.1, bias −3.7),
  because the stop line stays clear and the reset fires. A real system has the same blind spot.
- **Cars waiting outside the network** are invisible to the sensors, as they are to the lanes.
- **One lane per direction.** Cars changing lanes between the sensors would cause drift; the
  reset limits it, but this has not been measured.
- **Python cannot fully seal off data.** The tests prove that nothing handed to a controller
  contains or leads to exact values; they cannot stop code that deliberately calls TraCI.

## Left out on purpose
Camera-like area detectors (optional in the plan), sensor faults (change 7, undecided), and
storing or showing sensor data in PostgreSQL, the API or the dashboard.

## How it will be checked
1. Every incoming lane of the corridor and the 3 × 4 grid has both sensors at the right place.
2. Counts, occupancy and speed agree with SUMO's own detector output.
3. A controller's inputs are searched recursively for exact values. Also, replacing all exact
   lane values with nonsense leaves those inputs unchanged.
4. The estimator passes hand-worked cases: arrival, discharge, blocked exit, reset, drift.
5. Results of `low`, `medium`, `high` and `varied` are identical to those before the change.
6. The error of the final code is reported for `varied` tuning seeds and compared with this record.
7. `detectors.jsonl` validates against the new contract in CLI and API runs.

## Implementation notes
- **Code:** `traffic_simulation/sensors.py` (placement, reports, estimator, contract checks). The
  backend adds the loops and reads them; the runner passes only their reports to controllers.
  Tests: `services/simulation/tests/test_sensors.py`.
- **Names:** `Snapshot.sensors`, `Snapshot.queues` and `Snapshot.sensor_time_s` (end of the latest
  complete interval). Before the first interval ends they are empty. `NetworkInfo` gained
  `lane_lengths_m` and `detectors`. An incomplete interval at the end of a run is not reported.
- **Occupancy is computed from entry and leave times.** SUMO 1.28's live occupancy value
  (`LAST_STEP_OCCUPANCY`) reads 0 in the step in which a car already on the sensor drives off,
  which put one-minute values off by up to 12 percentage points. The computed value equals SUMO's
  own statistics.
- **Old results are unchanged:** observations, live updates, KPIs and spillback of `low`, `medium`,
  `high` (seed 42) and `varied` (seed 1001) are identical before and after this change.
- **Final error on the tuning seeds:** the same as measured for the proposal. Queue 0.88 overall,
  0.37 / 4.09 / 4.87 for true queues of 0–7 / 8–15 / 16+, and 7.06 around incidents. Vehicles on
  the lane: 0.21 overall and 0.94 with 16 or more queued (sampled every 5 s). At their own 600 s
  duration, `medium` and `high` have a queue error of 2.8 and 5.4 (the figures above were for
  1800 s).
- **Cost:** about 5% more run time, and 5 MB of `detectors.jsonl` per one-hour run.
