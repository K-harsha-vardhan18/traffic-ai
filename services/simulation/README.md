# Module 1: SUMO network generator and runner

Worktree: traffic-ai-simulation; branch: feature/sumo-simulation. Real SUMO integration
was verified locally by the user on Windows with SUMO 1.28.0, as recorded below.
No approved contracts have changed.

## Windows setup

Install standard Windows CPython 3.12 and the official 64-bit SUMO distribution from
[SUMO downloads](https://sumo.dlr.de/docs/Downloads.php). Both sumo and netconvert are
required; sumo-gui is optional. No system-wide installation is performed by this module.
SUMO_HOME is the directory containing bin and tools. Match the TraCI release to SUMO.
See the [official TraCI guide](https://sumo.dlr.de/docs/TraCI/Interfacing_TraCI_from_Python.html).

Run in normal PowerShell, adjusting the SUMO path to your installation:

```powershell
Set-Location 'C:\Users\synch\Documents\Codex\2026-11-17\implement-1-project-setup-sumo-network\outputs\traffic-ai-simulation'
py -3.12 -m venv .venv
$env:SUMO_HOME = 'C:\Program Files (x86)\Eclipse\Sumo'
$env:PATH = "$env:SUMO_HOME\bin;$env:PATH"
sumo --version
netconvert --version
.\.venv\Scripts\python.exe -m pip install -e services/simulation
# Replace VERSION with the numeric SUMO release printed above:
# .\.venv\Scripts\python.exe -m pip install 'traci==VERSION'
.\.venv\Scripts\python.exe -c "import sys, traci; from importlib.metadata import version; print(sys.executable); print(traci.__file__); print(version('traci'))"
.\.venv\Scripts\python.exe -m pip check
```

SUMO_HOME is optional when binaries are on PATH. TraCI comes from pip, not an injected
SUMO tools path. Use this worktree's own virtual environment.

## CLI

```powershell
.\.venv\Scripts\python.exe -m traffic_simulation --scenario low --output artifacts/low-42
.\.venv\Scripts\python.exe -m traffic_simulation --scenario medium --output artifacts/medium-42
.\.venv\Scripts\python.exe -m traffic_simulation --scenario high --output artifacts/high-42
# Overrides replace the scenario's own values and are recorded in metadata.json:
.\.venv\Scripts\python.exe -m traffic_simulation --scenario medium --seed 7 --duration 300 --output artifacts/medium-7
.\.venv\Scripts\python.exe -m traffic_simulation --gui --scenario medium --step-length 0.5 --output artifacts/gui-42
# A scenario YAML file outside the registry (local development):
.\.venv\Scripts\python.exe -m traffic_simulation --config my-scenario.yaml --output artifacts/custom
```

The installed console command is also `traffic-simulation`. Choose a new output directory
for each invocation; existing directories are refused. Duration must be a whole multiple
of step length. observations.jsonl is flushed every step; metadata.json and summary.json
are written atomically, and summary.json only after observations.jsonl is closed, so
`traffic-ingestion follow` can ingest the run live. Ctrl+C cancels and closes SUMO. Exit codes: 0 complete, 130 cancelled,
1 failure. Progress is printed to stderr every 100 steps; stdout receives a JSON summary
with simulated duration, arrivals, waiting and queue statistics. Failed/cancelled runs
can contain partial observations; inspect summary status before consuming them.

## Scenario configs

Every run is driven by a YAML scenario config. Registered scenarios live in
src/traffic_simulation/scenarios/ (`low`, `medium`, `high` and `varied` on the corridor; `grid`, 12
signals with turn lanes; `grid-jam`, the same grid with 400-600 instead of 100-300 cars per hour at each entry,
the spillback scenario of decision 0025); the file name must equal its `id`. API runs should only use registered names
(see docs/interfaces.md).

```yaml
format: traffic-ai/scenario@1
id: medium
description: "..."
network:
  id: corridor-3                     # label recorded with each run
  generator: grid                    # only generator so far
  rows: 1
  columns: 3                         # 1 x 3 = the 3-intersection corridor
  spacing_m: 300                     # optional from here down (defaults shown)
  arm_length_m: 250
  boundary_length_m: 300
  lanes_per_direction: 1
  speed_mps: 13.89
demand:
  vehicles_per_hour_per_entry: 600   # seeded exponential arrivals at each of 8 entries
seed: 42
duration_s: 600
step_length_s: 1
time_to_teleport_s: -1               # optional; -1 disables SUMO teleports
controller:
  type: fixed_time                   # any registered controller
  interval_s: 5                      # optional; decision interval, whole steps
  min_green_s: 5                     # optional; bounds enforced on every command
  max_green_s: 60                    # optional
```

Parsing is strict: unknown or missing keys, a different `format`, an unknown network or
controller, and non-whole step counts are rejected before SUMO starts. metadata.json
records the effective config (after CLI overrides) and the YAML file's SHA-256.

### Turn lanes and turning traffic (decision 0024)
Format `traffic-ai/scenario@4` adds two network options; `grid.yaml` uses both:

```yaml
network:
  rows: 3
  columns: 4
  turn_lanes: true      # two lanes per road: lane 0 straight and right, lane 1 only left
  turn_share: 0.3       # at every junction 30% of the cars that have not turned yet turn
```

- With `turn_lanes`, every turn leads into both lanes of the next road, so SUMO puts each car into the lane of
  its next turn before the sensors see it (lane changes after the advance sensor: under 3%). SUMO then adds a
  protected 6 s left-turn green after each through green: 4 greens per junction, each followed by yellow
  and all-red. `metadata.json` gives every lane its turns (`lanes.*.movements`), and the movement shares
  say which lane of the next road the cars of each turn take.
- With `turn_share`, each car turns at most once, half of them left and half right, then drives straight
  to the edge. Without it, routes are those of decision 0003: cars from the west and east drive straight,
  cars from the north and south may turn at their first junction.
- Without these options every network, route file and result is as before.

### Random, time-varying demand (decision 0012)

`low`, `medium` and `high` have one constant rate and serve as regression and demo scenarios.
`varied` (format `traffic-ai/scenario@3`) has a `demand.profile` with ranges instead. Each seed
draws its own base rate per entry, one peak, 0-3 short surges and 0-1 incidents (a broken-down
car that blocks a lane). The same seed always gives the same scenario:

```powershell
.venv\Scripts\python.exe -m traffic_simulation --scenario varied --seed 1001 --output artifacts/varied-1001
```

`demand.vehicle_shares` (decision 0015) adds a vehicle mix: each run draws its share of trucks,
buses, cautious drivers and quick drivers; all others are the standard car. The types are in
`traffic_simulation/vehicles.py`. The shares are assumptions, not counts from a real road. A type
whose time gap is shorter than the simulation step is rejected, because SUMO would then produce
collisions.

Seed lists for training, tuning and final tests are defined only in
`traffic_simulation/seeds.py` (`seeds("train")`, `split_of(seed)`). Never train, tune or select
anything on a test seed; `require_development(seeds)` raises an error for them.

## Data for forecasting

```powershell
# 80 one-hour runs: every training and tuning seed, with fixed signals and with random green times.
.venv\Scripts\python.exe -m traffic_simulation.collect --output artifacts/forecast-runs --workers 8
# The same on the 12-signal grid (about 40 min with 10 processes, 2.4 GB):
.venv\Scripts\python.exe -m traffic_simulation.collect --scenario grid --output artifacts/forecast-runs-grid --workers 10
```

It keeps only metadata.json, detectors.jsonl, signals.jsonl and summary.json per run (about 0.5 GB in
total) and refuses test seeds. `random_green` draws the length of every green phase (10-60 s) from
the seed; it exists only here and cannot be chosen for other runs (decision 0016). The next step is
in `services/forecasting/README.md`.

`--exact` also keeps updates.jsonl (true numbers of cars) and full_roads.json (how many cars were on a lane
whenever its queue reached its start, decision 0022), only for checking the queueing model
(`services/optimization/README.md`).

`--exact` also keeps `updates.jsonl`, with the true cars and queues of every second. It is only for
checking the queueing model against SUMO (`services/optimization/README.md`, decision 0019).

## Controllers

All signal controllers implement `traffic_simulation.controllers.Controller`, so they run
on identical scenarios. Every `interval_s` the runner passes a read-only `Snapshot`
(simulation time, per-intersection phase index, signal state, time in phase from SUMO's
`getSpentDuration`, remaining time, sensor reports, queue estimates and the signal of every lane). The controller returns a
list of `GreenDurationCommand(intersection_id, remaining_s)`; an empty list keeps the plan.

Controllers know only what a real intersection measures (decision 0014). Every incoming lane has
two induction loops: `advance`, 15 m after the lane starts, and `stop`, 5 m before the stop line.
Every 5 s `Snapshot.sensors[lane]` holds each loop's vehicle count, occupancy and mean speed, and
`Snapshot.queues[lane]` an estimate of the vehicles on the lane and of its queue. Exact queues,
vehicle ids and positions, the drawn demand and the seed are not available; a test searches
everything a controller receives for them. Estimated queues are about 1.2 vehicles off on average,
but 4-5 (mostly too high) once 8 or more are queued (decision 0015). KPIs, spillback and the dashboard keep
using exact data.

Safety: a command can only set how much longer the *current green* phase lasts. Yellow and
all-red phases are never shortened or skipped, so the compiled clearance sequence always
runs. `validate_commands` rejects commands for unknown or duplicate intersections,
non-green phases, non-finite or negative values, and greens outside
[`min_green_s`, `max_green_s`]; a rejected command fails the run (nothing is sent to SUMO).
Applied commands are recorded per step in diagnostics.jsonl (`controller_commands`) and
counted in summary.json (`controller_commands_applied`).

Controllers of this package (decision 0020):

| `controller_type` | Rule |
| --- | --- |
| `fixed_time` | 30 s for each direction: netconvert's static programs, unchanged |
| `webster` | Fixed green times per junction from Webster's formula and the scenario's average traffic |
| `reactive` | Keeps a green until its queue is gone and hardly any car comes, then switches if somebody waits |
| `max_pressure` | Switches when another direction has clearly more cars waiting and more room ahead |
| `actuated` | SUMO's built-in control, with its own sensors; decides every second instead of every 5 s |

Their settings were tuned on the tuning seeds and are in `baselines.json`; `metadata.json` says under
`controller_settings` what a run used. Choosing the next phase (rather than
only the green length) is not supported yet; it needs explicit transition validation.

Other packages can add controllers without this package depending on them: they name the class under the
entry point `traffic_simulation.controllers` in their pyproject.toml. `services/optimization` adds
`predictive` this way (decision 0021). It can be used on the command line, in scenario files, in
comparisons and on the Runs page, which offers every installed controller (decision 0023). It refuses test
seeds until the final comparison; the API answers 422 when such a run is created.

A controller may say what it did in its run (`Controller.report()`): the command line and the API write it
to controller.json. `predictive` reports its decisions, the ones that failed and fell back to the signal
programs, which forecast it used, and how long its decisions took.

## "Beat the AI" (decision 0027)

`game.py` plays one round: a player and `predictive` run the same junction with the same cars in two SUMO
processes, second by second. `game.yaml` has the junction and its traffic; it is not in the scenario list, and its
seeds (5001-5999, split `game`) are never used for models or results. `Player` is a controller like the others: it
only ends greens, within the same limits. `GameBackend` also reads the cars' positions and lost time, for the page
and the score only. The AI may use its forecast model on this one unknown junction, where it was checked
(`Controller.forecast_also_on`). The API plays rounds (`traffic_api/games.py`).

## Compare controllers

```powershell
# Every controller on exactly the same cars, ten tuning seeds (about 10 min with 8 processes):
.venv\Scripts\python.exe -m traffic_simulation.compare --output artifacts/comparison --workers 8
# Choose the settings again (280 one-hour runs, about 30 min), writes a new baselines.json:
.venv\Scripts\python.exe -m traffic_simulation.tune --output artifacts/tuning --workers 8
```

`compare` also takes `--scenario`, `--controllers`, `--seeds` and `--duration`. It prints the average delay
per car, the difference to `fixed_time` with a 95% interval, the longest wait, the share of cars that wait
over 5 minutes, the longest red while a car waited, spillbacks, green into a full road (lane-seconds per hour
in which a lane had green and a waiting car while a road behind its junction was full, decision 0022,
`traffic_simulation.fullroads`), how a jam spreads (decision 0025, `traffic_simulation.spread`: lane-seconds per
hour in which roads between junctions and entry roads were full, spillbacks passed on from a full road to a lane
that feeds it, and the longest chain of roads that filled up one after the other), fallbacks (decisions that
failed, decision 0023), collisions and teleports. A second table has
the delay and the longest wait per road where cars enter, so that nobody's gain hides somebody's loss
(change 6). Everything is also in `comparison.json`. Delay is time lost compared with driving freely, plus the time
spent waiting to enter; cars still on their way at the end count too. `--car-following IDM` drives every
vehicle with SUMO's IDM instead of its default Krauss (change 11, decision 0026; without it SUMO starts exactly as
before). Test seeds are refused: the final comparison is `traffic_simulation.experiment`.

## The experiment comparison (step 28)

```powershell
# A development run: every scenario, both driving models, all controllers, the tuning seeds (or --seeds):
.venv\Scripts\python.exe -m traffic_simulation.experiment run --output artifacts/experiment-dev --workers 12
# Rebuild its tables and charts without simulating:
.venv\Scripts\python.exe -m traffic_simulation.experiment report --from artifacts/experiment-dev
```

`run` simulates `varied`, `grid` and `grid-jam` under Krauss and IDM with every controller and seed, and appends
each finished run to `runs.jsonl`; started again with the same directory it finishes what is missing. Then it
writes `summary.json`, `report.md` and SVG charts (`traffic_simulation/report.py`): per scenario and driving
model the rank and delay of every controller, `predictive` minus each other controller paired by seed with a 95%
interval and a verdict ("better" only if the whole interval is below 0), every case where it does not clearly win,
the ranking under both driving models, spillback, fairness, fallbacks, collisions and teleports. `--forecast`
adds the report of `traffic_forecasting.final_test`.

`run --final --this-is-the-final-comparison` is the final comparison: the 20 test seeds, the whole plan, each
scenario for its full duration, once (decision 0026). It runs only from a committed working tree and records the
commit; write it under `artifacts/` (ignored by git) and copy the finished report into `docs/results/`. It was
made on 2026-12-21/22: [docs/results/step-28/report.md](../../docs/results/step-28/report.md). Do not run it
again; the test seeds are used up. Fixes to how results are shown go through `report --from`.

## Network and reproducibility

Networks are generated from code, never hand-drawn: `traffic_simulation.network` builds a
`rows x columns` grid of signalized junctions from the scenario's `network` block and writes
SUMO plain XML (network.nod.xml, network.edg.xml) into each run directory. netconvert then
compiles network.net.xml and generates all non-U-turn connections and static traffic light
programs. The 3-intersection corridor (1 x 3) and larger grids (for example 3 x 4 = 12
signals) use the same generator; only parameters differ.

The dashboard draws networks from the same nodes and edges: `traffic_simulation.network.layout`
returns them as JSON (`traffic-ai/network-layout@1`, SUMO coordinates, lane ids per edge), and
`python -m traffic_simulation.layout --scenario medium --output <file>` (or `--rows 3 --columns 4`)
writes it. The committed copies in `apps/frontend/src/data/networks/` are checked against the
generator by `tests/test_network_layouts.py`; regenerate them after changing the generator.

Naming: junctions `J1..Jn` row-major from the north-west (row 0 at y = 0, rows extend
south); boundary nodes `N<c>`/`S<c>` per column and `W<r>`/`E<r>` per row (just `W`/`E` with
one row); edges `<from>_<to>`; lanes SUMO's `<edge>_<index>`. East-west roads have
priority 2, north-south roads priority 1. For 1 x 3 the generated XML is byte-identical to
the original hand-written corridor files (kept as golden fixtures in tests/fixtures/), so
earlier results reproduce exactly. Default corridor geometry: 300 m spacing, 250 m
north/south arms, W/E boundaries 300 m from the outer junctions, one lane per direction
at 13.89 m/s.

Every incoming lane of every signalized junction is measured (4 x lanes per road x
junctions; 12 for the corridor, 96 for `grid`), excluding internal and boundary-outbound
lanes. Mapping uses compiled edge `to` attributes, not lane-name guessing. Lane and signal values come
from SUMO subscriptions, one round trip per step (a step on `grid` takes about 30 ms).

netconvert receives 30 s green, 3 s yellow, 2 s all-red settings. Its generated static
phases (including any protected turns) are exported to phases.json. Each array index is
the phase ID for that intersection; states and durations identify exactly which movements
are enabled in that SUMO version. Runtime diagnostics report phase IDs and signal states.
Controllers may lengthen or shorten green phases only (see Controllers).

The low/medium/high scenarios use seeded exponential arrivals at 180/600/1200
vehicles/hour per external entry, respectively (2 x rows + 2 x columns entries; eight for the corridor). Congestion can delay insertion,
so demand is not guaranteed realized flow. W/E vehicles drive straight along their row and
cross every junction in it. N/S vehicles pick uniformly between straight along their
column, or a left or right turn at their first junction followed by that row to a boundary.
Turning ratios are not configurable yet. Explicit
vehicle departures are sorted. Same seed/configuration and SUMO/netconvert versions give
reproducible demand; the smoke test checks numerical reproducibility. Teleportation is
disabled by default (`--time-to-teleport -1`), so gridlock stays visible as queues;
pass a positive number of seconds to let SUMO teleport blocked vehicles. Either way,
teleports and collisions are counted every step and reported in summary.json, and the
per-step vehicle IDs are in diagnostics.jsonl. The simulation ends at the fixed horizon
even if vehicles remain queued.

## Artifacts and interfaces

- observations.jsonl: ONLY canonical TrafficObservation v1 fields, validated with format
  checking before output. Schema is loaded from packages/contracts in an editable install;
  wheel users must supply `--schema` with the canonical schema path.
- detectors.jsonl: one `DetectorObservation` 1.0.0 per road sensor and 5 s interval (decision 0014,
  `traffic_simulation.sensors`): the input for forecasting features.
- kpis.json: traffic KPIs per lane, approach, intersection and network for each window
  (`--kpi-window`, default 300 s): arrival and departure rates, throughput, queue mean/max,
  halted vehicle-seconds and mean delay. Definitions and how they are checked against SUMO's
  own laneData and tripinfo output: decision 0009 (`traffic_simulation.kpis`).
- signals.jsonl: one `SignalObservation` 1.0.0 per incoming lane at the same times: its signal colour and
  for how long it has had it (decision 0016).
- demand.json: what the seed drew (base rates, peak, surges, incidents, vehicle mix), the seed's split and the
  expected rate per entry and minute (decision 0012). It contains the future: use it to check
  and explain runs, never as a forecasting feature or controller input.
- spillback.json: spillback per incoming lane (decision 0013, `traffic_simulation.spillback`).
  It lists each lane's length, storage (vehicles at 7.5 m jam spacing) and peak queue
  occupancy, plus every spillback event with its road, upstream node (`signal` or `entry`),
  start/end time, peak occupancy and blocked seconds. An event starts when the queue fills
  90% of the lane and ends below 80%; it counts if it lasts at least 5 s. API runs write it
  too. It is a run artifact, not a shared contract.
- controller.json: what the controller says about its run, if it says anything (decision 0023); `predictive`
  does. Written by the command line and the API; a run artifact, not a shared contract.
- updates.jsonl: one `SimulationUpdate` 1.0.0 per step (plus status changes), the same
  messages the API's live WebSocket sends (decision 0007): signal phase/state/timings per
  intersection, lane values equal to that step's observations, and run totals. Built in
  memory by `traffic_simulation.live.LiveUpdates`; flushed every step.
- diagnostics.jsonl: LOCAL non-contract lane waiting time seconds, occupancy percent,
  signal states, arrived/departed IDs, halted vehicle IDs, and the IDs of vehicles that
  started a teleport (`teleport_started_ids`) or collided (`colliding_vehicle_ids`)
  in that step. Do not ingest this file as
  TrafficObservation. These fields are unsupported by v1 and are not added to it.
- summary.json: status, simulated seconds, departed/completed counts, average completed
  waiting seconds, mean/max lane-sample queues, observation count, `teleports_started`,
  `colliding_vehicles` (each vehicle involved counts once per collision step, so a
  two-car crash adds 2), the `time_to_teleport_s` setting, and error text.
- metadata.json: run UUID, config, SUMO/netconvert versions, command and fixed road facts (`lanes`,
  and `signals`: phases, and the lane, exit and share of every movement). Also retained:
  phases.json, run.sumocfg, network.nod.xml, network.edg.xml, network.net.xml,
  demand.rou.xml, sumo.log, netconvert.log.

Counts/speed are end-of-step snapshots; queue means speed below 0.1 m/s. Empty-lane mean
speed is zero; interval_s is elapsed simulated time since the previous sample. UUID5 IDs
are deterministic for the same run_id, step and lane. CLI run UUIDs intentionally differ;
compare numerical measurements excluding IDs across CLI reruns. API users may supply run_id.

Completed waiting time is an approximate step-sampled integral of speed below 0.1 m/s
over all lanes, divided by arrivals. It is null when no vehicles arrive; unfinished
vehicles are excluded. Lane waiting diagnostics are SUMO's current waiting-episode sum,
not that integral. These outputs are replay files, not PostgreSQL/API integration.

## Lifecycle

Runner accepts backend, validation and output callbacks. start(), step(), pause(),
resume(), stop() run on one orchestration thread. A paused step is a no-op; stop is
idempotent. CLI runs continuously; pause/resume are Python API operations, not stdin
commands. Errors trigger failed state and cleanup. The backend closes TraCI, waits for
its owned subprocess, then terminates/kills only that process if necessary. No global
process killing or OS suspension is used. Validation failure does not emit that step.

## Tests and actual verification

After setup above, execute:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s services/simulation/tests -v
# Integration test only:
$env:PYTHONPATH = "$PWD\services\simulation\tests"
.\.venv\Scripts\python.exe -m unittest test_simulation.IntegrationTests -v
```

The smoke test compiles the network and runs two 120-second simulations. It requires
arrivals/departures, checks 12 lanes at three signals, validates all observations and
compares them with a fixed run UUID. Missing binaries skip cleanly; installed but broken
binaries fail. GUI behavior needs a separate manual run.

Agent results: 15 unittest cases discovered, **13 passed, 2 skipped** (SUMO missing and
jsonschema absent from runnable MSYS2 Python). Syntax compilation and whitespace checks
passed. Ajv from the existing foundation Node environment validated a Python mapper
output against the unchanged schema and rejected three invalid variants. Standard
CPython execution failed once with `Unable to create process using ...`; no repeated
sandbox troubleshooting was attempted. These were the initial agent-side results.

Subsequent user-run verification on Windows with standard CPython 3.12 and SUMO 1.28.0:

- netconvert succeeded and reported static signal programs at J1, J2 and J3.
- `python -m pytest tests services/simulation/tests -v -ra`: **21 passed, 1 warning
  in 7.50 seconds**, including the real SUMO same-seed reproducibility test; no skips.
- Medium demand, seed 42, 1-second steps, 600-second headless run: completed with
  7,200 observations, 647 departed vehicles, 355 completed vehicles, and no error.
  Average completed waiting time was 75.2676 s; mean lane-sample queue was 8.2308
  vehicles and maximum lane queue was 31 vehicles.
- User opened the generated configuration in SUMO-GUI 1.28.0 and confirmed vehicles
  moving and traffic lights changing at all three intersections.

These results were supplied by the user, not rerun in the agent sandbox. The remaining
warning is Starlette's httpx fallback deprecation in the foundation API test; no tests
were weakened and no shared contracts were changed. To run the combined suite, install
the foundation test/API extras in this worktree and run:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]" -e apps/api -e services/simulation
.\.venv\Scripts\python.exe -m pytest tests services/simulation/tests -v -ra
```

## Limitations

No calibrated traffic model, pedestrian traffic, real-road signal safety guarantee,
ML, optimization, database or HTTP integration. GUI inspection confirms movement, not
real-world timing calibration or safety. Only regular grids are generated (no irregular
spacing, one-way streets, or per-approach lane counts), and demand on larger grids is
uncalibrated. Turn lanes run the full length of the road (no short turn bays), so a long left-turn
queue never blocks through traffic, and a car turns at most once. Python/SUMO versions are not locked.
High-demand runs can produce large diagnostic files.
