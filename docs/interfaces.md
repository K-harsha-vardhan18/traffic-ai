# Initial interfaces — v1.0.0

Only `GET /healthz` is implemented: HTTP 200, `{"status":"ok"}`. This is liveness,
not database readiness. All other endpoints and transports below are proposed.

| Producer → consumer | Proposed transport | Contract / behavior |
| --- | --- | --- |
| UI → API | POST /v1/runs | SimulationRun with status=created; 201 after persistence |
| UI → API → Simulation | POST /v1/runs/{run_id}/commands | SimulationCommand; 202 after acceptance |
| Simulation → Ingestion | UTF-8 JSONL, one observation per line, flushed per step; followed live | TrafficObservation |
| Ingestion → Forecasting | Validated persisted observation query | TrafficObservation records |
| Forecasting → Optimization / API | Validated JSON artifact initially | TrafficForecast |
| Optimization → Simulation / API | Validated JSON artifact initially | SignalDecision |
| UI → API | GET /v1/runs/{run_id} | SimulationRun |

All payloads include schema_version=1.0.0 and a UUID run_id. IDs are opaque strings except
UUID event/run/command IDs. Schema files in packages/contracts/schemas are authoritative;
format checking must be enabled. Payloads reject unknown fields. No endpoints above should
be treated as available until implemented and tested. Proposed errors: 404 unknown run,
409 invalid state/duplicate ID with conflicting contents, 422 invalid payload.
An accepted command is not a completed run. Repeating an identical command_id is idempotent.
The path and body run_id must match. A start command references an existing created run;
stop requests cancellation of a running run. Terminal runs cannot restart under the same ID.
Proposed lifecycle: created → running → completed/failed/cancelled.

Live boundary (implemented): the simulation writes `metadata.json` atomically once SUMO
starts, appends and flushes `observations.jsonl` every step, and writes `summary.json`
atomically only after closing the observation file. `traffic-ingestion follow` relies on
this order to ingest during the run without blocking the simulation.

## Measurement semantics
TrafficObservation describes one incoming lane at simulation_time_s. vehicle_count counts
vehicles currently present; queue_length_vehicles counts halted vehicles (speed < 0.1 m/s).
mean_speed_mps is the current lane average, zero for an empty lane. interval_s is the time
since the preceding scheduled sample (the configured cadence for the first sample).
It is not a flow count. Ingestion deduplicates observation_id and requires queue <= vehicle
count, matching run/lane IDs, and monotonic sample times per run/lane. These relational
invariants are service validations, not guaranteed by the JSON Schemas.

SimulationRun duration_s and step_length_s use seconds; require step_length <= duration.
The runner resolves scenario_id from an approved local scenario registry, not an arbitrary
filesystem path. The fixture's scenario does not yet exist.
TrafficForecast predicts expected queue length, allowing fractional counts, at
issued_at_simulation_time_s + horizon_s; model_version identifies the producing model.
SignalDecision specifies a network-defined phase_id, start simulation time, and positive
duration_s. Simulation validates phase existence, clearance/min/max timing, and staleness.
No raw SUMO phase state string is accepted as a safety shortcut.

## Contract changes
Initial creation is authorized by the project initialization request. Future modifications
require a decision proposal and maintainer approval before edits, affected producer/consumer
review, updated positive/negative fixtures and tests, and an explicit version rollout.
No Python or TypeScript model copies should diverge from these canonical schemas.
