# Interfaces

Implemented: `GET /healthz` (HTTP 200, `{"status":"ok"}`; liveness, not database readiness),
the three run endpoints below (`POST /v1/runs`, `GET /v1/runs/{run_id}`,
`POST /v1/runs/{run_id}/commands`; step 9, decision 0006) and the live JSONL boundary.
The optimization transport is still proposed.

| Producer → consumer | Transport | Contract / behavior |
| --- | --- | --- |
| UI → API | POST /v1/runs (implemented) | SimulationRun 1.2.0 (with `controller_type`, decision 0008) with status=created; 201 after persistence, 200 for an identical repeat; 1.0.0/1.1.0 accepted and upcast with `fixed_time` |
| UI → API | GET /v1/scenarios (implemented) | ScenarioCatalog: registered scenarios and controllers, read from the registries on each call (decision 0008) |
| UI → API | GET /v1/runs?status=&limit= (implemented) | `{"runs": [SimulationRun…], "live_run_ids": [uuid…]}`, newest first; `live_run_ids` = runs this API process controls (decision 0008) |
| UI → API → Simulation | POST /v1/runs/{run_id}/commands (implemented) | SimulationCommand; 202 after acceptance, body is the SimulationRun after the command |
| Simulation → Ingestion | UTF-8 JSONL, one observation per line, flushed per step; followed live | TrafficObservation |
| Simulation → Forecasting | `detectors.jsonl` in each run directory, one row per sensor and 5 s interval (written since step 17a; read by `traffic_forecasting`) | DetectorObservation 1.0.0 (decision 0014). Forecasting features use this, never TrafficObservation, which is exact simulator state |
| Simulation → Forecasting | `signals.jsonl` in each run directory, one row per incoming lane at the same times as `detectors.jsonl` (implemented) | SignalObservation 1.0.0 (decision 0016). `metadata.json` adds the fixed road facts under `lanes`: intersection, length and feeding lanes |
| Simulation → Optimization | `signals` in `metadata.json`: phases, and lane, exit lane, movement and share of every character of a signal state (implemented, decision 0019) | none, run artifact |
| Forecasting → Ingestion | `forecasts.jsonl` in the run directory of API runs, flushed per step, followed live into `traffic_forecasts` (implemented) | TrafficForecast 2.0.0 (decisions 0017 and 0018); one message per lane and horizon every 5 s from 60 s on |
| Forecasting → Optimization | In memory (`LiveForecaster.latest`); used from step 23 | none, same process |
| Forecasting → files | `forecast_report.json` in the run directory, written before `summary.json` (implemented) | ForecastReport 1.0.0, all horizons |
| UI → API | GET /v1/runs/{run_id}/forecasts?horizon_s= (implemented) | ForecastReport 1.0.0 (decision 0018): from memory while the run is live in this process, else the run's `forecast_report.json`; without `horizon_s` all horizons; 404 unknown run, 422 unknown horizon, 409 with the reason if the run has no forecasts |
| UI → API | POST /v1/games (implemented) | GameRound 1.0.0 with status `ready` (decision 0027); 201 once the unseen first minute is simulated; 409 while a run or another round is active; 422 for a round number outside 1-999 |
| UI → API | POST /v1/games/{game_id}/commands (implemented) | GameCommand 1.0.0 (`end_green`, `abandon`); 202 with the GameRound; 409 if it is not possible right now |
| UI → API | GET /v1/games/{game_id}, GET /v1/games/{game_id}/replay (implemented) | GameRound; `{"player": [GameUpdate…], "ai": [GameUpdate…]}`, 409 until the round is completed; 404 for all but the latest round |
| API → UI | WebSocket /v1/games/{game_id}/live (implemented) | GameUpdate 1.0.0, the player's side only, one per simulated second; the round starts when the browser connects and is abandoned after 15 s without one; close codes as for runs |
| Optimization → Simulation / API | Validated JSON artifact initially | SignalDecision |
| UI → API | GET /v1/runs/{run_id} (implemented) | SimulationRun |
| API → UI | WebSocket /v1/runs/{run_id}/live (implemented) | SimulationUpdate, server push only; ≤ 10 msg/s per client, latest wins; final update then close 1000; 4404 unknown run, 4409 not live in this process |
| Simulation → replay | `updates.jsonl` in each run directory (implemented) | SimulationUpdate, every message in sequence order (same schema as the WebSocket) |
| UI → API | GET /v1/runs/{run_id}/kpis (implemented) | TrafficKpis 1.0.0 (decision 0010): the in-memory report of a run live in this process (last window partial), else the run's `kpis.json`; 404 unknown run, 409 no KPIs available (not started, or another process's run); gzip for large bodies |
| API package → browser demo | `apps/frontend/demo/`, written by `python -m traffic_api.demo record` (implemented, decision 0028) | One folder per recording with a list of SimulationUpdate (every 2 s, one decimal), TrafficKpis and ForecastReport; `round.json.gz` with GameRound and its replay; `index.json` with every SimulationRun, its delay, and the averages of step 28. Gzip-compressed JSON |
| Simulation → files | `kpis.json` in each run directory, written before `summary.json` (implemented) | TrafficKpis 1.0.0; CLI windows 300 s (`--kpi-window`), API runs `TRAFFIC_KPI_WINDOW_S` (default 60 s) |

All payloads include their schema's `schema_version` (per schema, see
`packages/contracts/README.md`) and a UUID run_id. IDs are opaque strings except
UUID event/run/command IDs. Schema files in packages/contracts/schemas are authoritative;
format checking must be enabled. Payloads reject unknown fields. No endpoints above should
be treated as available until implemented and tested. Errors: 404 unknown run,
409 invalid state/duplicate ID with conflicting contents, 422 invalid payload, 503 database
not configured or unreachable.
An accepted command is not a completed run. Repeating an identical command_id is idempotent.
The path and body run_id must match. A start command references an existing created run;
stop requests cancellation of a running or paused run, or of a created run that never started.
Terminal runs cannot restart under the same ID. Pause, resume and stop of a started run only
work in the API process that started it (decision 0006); otherwise 409.

Lifecycle (decision 0005; enforced by ingestion's status transitions):

| From | To |
| --- | --- |
| created | running, failed, cancelled |
| running | paused, completed, failed, cancelled |
| paused | running, failed, cancelled |
| completed / failed / cancelled | none (terminal) |

Pause and resume (implemented in step 9): `pause` is valid only for
a running run and `resume` only for a paused one; otherwise 409. A new command_id asking for
the state the run is already in is a 409, not a silent no-op. Pausing freezes simulation
time, so a paused-and-resumed run gives the same results as one run straight through. The
API applies a transition to the runner first and then stores it, one command per run at a
time, so a stored `paused` always means the runner is paused. A paused run must be resumed
before it can complete.

Live boundary (implemented): the simulation writes `metadata.json` atomically once SUMO
starts, appends and flushes `observations.jsonl` every step, and writes `summary.json`
atomically only after closing the observation file and `forecasts.jsonl`. `traffic-ingestion follow` relies on
this order to ingest during the run without blocking the simulation.

Live updates (decision 0007): after every step the simulation builds a `SimulationUpdate` in
memory (signal phases and states, lane values, totals) and appends it to `updates.jsonl`;
API-controlled runs also push it to WebSocket clients. Pause, resume, stop and failure publish
the latest snapshot again with the new status and the next `sequence`. Live messages and the
replay file use the same schema, so a demo mode can replay a run without a server.

## Measurement semantics
TrafficObservation describes one incoming lane at simulation_time_s. vehicle_count counts
vehicles currently present; queue_length_vehicles counts halted vehicles (speed < 0.1 m/s).
mean_speed_mps is the current lane average, zero for an empty lane. interval_s is the time
since the preceding scheduled sample (the configured cadence for the first sample).
It is not a flow count. Ingestion deduplicates observation_id and requires queue <= vehicle
count, matching run/lane IDs, and monotonic sample times per run/lane. These relational
invariants are service validations, not guaranteed by the JSON Schemas.

DetectorObservation is what a road sensor measured during the interval_s that ended at
simulation_time_s, so unlike TrafficObservation it is a flow count. vehicle_count counts vehicles
whose back passed the sensor; mean_speed_mps is their mean and null exactly when the count is 0;
occupancy_percent is the share of the interval the sensor was covered. A standing queue shows as
a count of 0 with high occupancy. detector_id is `<lane_id>:<position>`.

SignalObservation is the signal one incoming lane saw at simulation_time_s: green if any movement
from the lane has green, else yellow if any has yellow, else red. time_in_signal_s is the time
since that colour last changed, or since the start of the run. The planned next switch is left out
on purpose, because a controller can still change it.

SimulationRun duration_s and step_length_s use seconds; require step_length <= duration.
The runner resolves scenario_id from an approved local scenario registry, not an arbitrary
filesystem path. The fixture's scenario does not yet exist.
TrafficForecast predicts how many vehicles pass a lane's `advance` sensor from
issued_at_simulation_time_s until horizon_s later: the expected number, and a range that should hold
the true number in range_percent of cases (low_vehicles <= expected_vehicles <= high_vehicles; all may
be fractional). model_version identifies the producing model. Version 1.0.0 (a queue length) was never
produced and is not accepted.
ForecastReport compares those forecasts with reality. Every list in a lane has one value per entry of
issued_at_s; actual is the number the `advance` sensor counted from that moment until horizon_s later,
and null until then. scores cover all lanes and all forecasts with a known actual, next to two simple
forecasts. traffic says whether the scores are a fair guide: unseen, training (the model was trained on this
scenario and seed) or other (a scenario it was not trained on).
GameUpdate holds the cars' real positions, for the game page only; no controller or feature may use it. Both
delays are totals of all cars since the start of the round, including cars still waiting to enter.
SignalDecision specifies a network-defined phase_id, start simulation time, and positive
duration_s. Simulation validates phase existence, clearance/min/max timing, and staleness.
No raw SUMO phase state string is accepted as a safety shortcut.

## Contract changes
Initial creation is authorized by the project initialization request. Future modifications
require a decision proposal and maintainer approval before edits, affected producer/consumer
review, updated positive/negative fixtures and tests, and an explicit version rollout.
No Python or TypeScript model copies should diverge from these canonical schemas.
