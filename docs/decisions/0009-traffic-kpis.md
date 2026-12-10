# 0009 — Traffic KPI definitions and how they are checked

Status: accepted 2026-12-10 (user-approved work item "start step 14"). No shared contract
changes: `kpis.json` is a run artifact like `summary.json`. Serving KPIs to the dashboard
(step 15) will need a contract, proposed separately.

## Context
Plan step 14: "Calculate traffic KPIs — arrival rate, departure rate, mean delay, queue length,
throughput. *Done when:* KPIs agree with independently checked sample data." Later steps
(charts, congestion indicators, forecasting baselines, evaluation) all build on these numbers,
so their definitions have to be exact and stable.

## Decision
KPIs are computed per **lane**, **approach** (an incoming edge), **intersection** and
**network**, over fixed windows (default 300 simulated seconds), by
`traffic_simulation.kpis.KpiCollector`. It is fed every step from what SUMO reports: the
vehicle ids on each incoming lane, the halted vehicles (speed < 0.1 m/s, SUMO's threshold) and
the vehicles inside each signalized junction. For a window of covered duration T:

| KPI | Definition | Unit |
| --- | --- | --- |
| Arrivals / arrival rate | Vehicles whose front appears on the lane (approach) that were not on it the step before, including vehicles inserted there; ÷ T × 3600 | veh, veh/h |
| Departures / departure rate | Vehicles whose front leaves the lane (approach), i.e. crosses the stop line. Teleported vehicles are counted separately | veh, veh/h |
| Throughput | Departures from all approaches of an intersection ÷ T × 3600 | veh/h |
| Queue length | Halted vehicles on the lane (`TrafficObservation.queue_length_vehicles`); time mean and maximum of the per-step value, summed over lanes for approaches and intersections | veh |
| Halted vehicle-seconds | Lane: halted vehicles whose front is on it. Approach: also halted vehicles inside the junction whose back is still on it, the same as SUMO's laneData `waitingTime` | veh·s |
| Delay (mean) | Per vehicle: seconds halted on an approach plus inside the junction after its stop line, until it has cleared the junction; averaged over vehicles that cleared it in the window | s/veh |

Further rules:
- **Window assignment:** a step ending at t covers (t − step, t] and belongs to the window
  containing t − step, the same assignment SUMO's own output uses.
- **Insertion:** a vehicle inserted during a step gains no halted time or delay in that step,
  because it wasn't on the lane during it. It still counts as an arrival.
- **Run end:** vehicles still on an approach or in a junction when the run ends are reported
  (`still_on_approach`) rather than averaged, because their delay isn't finished.
- **Network totals** are sums over intersections: a vehicle crossing three intersections counts
  three times (`approach_arrivals`, `approach_departures`).

## How the KPIs are checked ("independently checked sample data")
1. **Hand-calculated trace** (`services/simulation/tests/test_kpis.py`): a two-approach, 8-step
   trace whose expected arrivals, departures, rates, queue means and maxima, halted time and
   delays are worked out by hand in the test's docstring. There are also hand-worked cases for
   a partial last window, teleports, waiting inside the junction, and a vehicle inserted
   standing still.
2. **SUMO's own statistics** (same file, real SUMO, `medium`, 600 s, oversaturated):
   - per lane and minute, arrivals = laneData `entered + departed` and departures =
     `left + arrived`, exactly;
   - per approach and minute, halted vehicle-seconds = laneData `waitingTime`, exactly;
   - per finished trip, the vehicle's delays summed over the intersections it crossed =
     tripinfo `waitingTime`, to 1e-6 (more than 100 trips).

   `TraCIBackend(lane_data_period_s=…, tripinfo_output=True)` writes those SUMO files for the
   check.

## Consequences
- **The backend now reports per step** the lane vehicle ids, the junction vehicles (with
  approach and whether the back is still on it), and uses TraCI **subscriptions** to fetch all
  vehicles' speed, road, lane position, odometer and route index in one round trip. Individual
  getters per vehicle made a 600 s `medium` run about 3x slower (52 s). With subscriptions it
  takes 12.5 s, faster than before this step (17 s). Results are unchanged (647 departed, 355
  completed, 75.2676 s, 7,200 observations).
- **Every CLI run writes `kpis.json`** (`--kpi-window`, default 300 s). API runs don't yet;
  step 15 decides how KPIs reach the dashboard.
- **Equality with SUMO relies on this network's geometry.** SUMO counts a vehicle on a lane
  while any part of it is there. The backend reproduces that for vehicles crossing a junction
  by remembering each vehicle's odometer at the stop line. Multi-lane approaches with lane
  changes are counted per lane the same way, but the SUMO comparison so far covers the
  single-lane corridor.
