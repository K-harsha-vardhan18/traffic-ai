# Module 1: SUMO corridor and runner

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
of step length. Ctrl+C cancels and closes SUMO. Exit codes: 0 complete, 130 cancelled,
1 failure. Progress is printed to stderr every 100 steps; stdout receives a JSON summary
with simulated duration, arrivals, waiting and queue statistics. Failed/cancelled runs
can contain partial observations; inspect summary status before consuming them.

## Scenario configs

Every run is driven by a YAML scenario config. Registered scenarios live in
src/traffic_simulation/scenarios/ (`low`, `medium`, `high`); the file name must equal
its `id`. API runs should only use registered names (see docs/interfaces.md).

```yaml
format: traffic-ai/scenario@1
id: medium
description: "..."
network: corridor-3                  # only network so far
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

## Controllers

All signal controllers implement `traffic_simulation.controllers.Controller`, so they run
on identical scenarios. Every `interval_s` the runner passes a read-only `Snapshot`
(simulation time, per-intersection phase index, signal state, time in phase from SUMO's
`getSpentDuration`, remaining time, and per-lane measurements). The controller returns a
list of `GreenDurationCommand(intersection_id, remaining_s)`; an empty list keeps the plan.

Safety: a command can only set how much longer the *current green* phase lasts. Yellow and
all-red phases are never shortened or skipped, so the compiled clearance sequence always
runs. `validate_commands` rejects commands for unknown or duplicate intersections,
non-green phases, non-finite or negative values, and greens outside
[`min_green_s`, `max_green_s`]; a rejected command fails the run (nothing is sent to SUMO).
Applied commands are recorded per step in diagnostics.jsonl (`controller_commands`) and
counted in summary.json (`controller_commands_applied`).

Registered controllers: `fixed_time` (runs netconvert's static programs unchanged; issues
no commands). Reactive, Max-Pressure, actuated, Webster and predictive controllers are
later plan steps and plug into the same interface. Choosing the next phase (rather than
only the green length) is not supported yet; it needs explicit transition validation.

## Network and reproducibility

Source SUMO plain XML is in src/traffic_simulation/network/. netconvert compiles it per
run and generates all non-U-turn connections and static traffic light programs. No
generated net.xml is checked in; network compilation passed locally with SUMO 1.28.0.
J1, J2, J3 form a connected east-west corridor with 300 m spacing, 250 m north/south arms,
and W/E boundaries 300 m from the outer junctions. Roads have one lane per direction at
13.89 m/s. All 12 incoming lanes are measured, excluding internal and boundary-outbound
lanes. Mapping uses compiled edge `to` attributes, not lane-name guessing.

netconvert receives 30 s green, 3 s yellow, 2 s all-red settings. Its generated static
phases (including any protected turns) are exported to phases.json. Each array index is
the phase ID for that intersection; states and durations identify exactly which movements
are enabled in that SUMO version. Runtime diagnostics report phase IDs and signal states.
Controllers may lengthen or shorten green phases only (see Controllers).

The low/medium/high scenarios use seeded exponential arrivals at 180/600/1200
vehicles/hour per external entry, respectively (eight entries). Congestion can delay insertion, so demand
is not guaranteed realized flow. W/E vehicles cross all three intersections. Side traffic
selects straight/left/right routes, then follows the corridor to a boundary. Explicit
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
- diagnostics.jsonl: LOCAL non-contract lane waiting time seconds, occupancy percent,
  signal states, arrived/departed IDs, halted vehicle IDs, and the IDs of vehicles that
  started a teleport (`teleport_started_ids`) or collided (`colliding_vehicle_ids`)
  in that step. Do not ingest this file as
  TrafficObservation. These fields are unsupported by v1 and are not added to it.
- summary.json: status, simulated seconds, departed/completed counts, average completed
  waiting seconds, mean/max lane-sample queues, observation count, `teleports_started`,
  `colliding_vehicles` (each vehicle involved counts once per collision step, so a
  two-car crash adds 2), the `time_to_teleport_s` setting, and error text.
- metadata.json: run UUID, config, SUMO/netconvert versions and command. Also retained:
  phases.json, run.sumocfg, corridor.net.xml, demand.rou.xml, sumo.log, netconvert.log.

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
real-world timing calibration or safety. Scaling requires extending source XML and
the three-junction registry/checks together. Python/SUMO versions are not locked.
High-demand runs can produce large diagnostic files.
