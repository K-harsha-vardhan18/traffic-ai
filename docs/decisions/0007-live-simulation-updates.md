# 0007 — Live simulation updates (WebSocket) and their replay file

Status: **accepted** 2026-12-09 (approved by the maintainer: "Approve, build it").
Implemented on branch `feature/live-updates`; see "Implementation notes" at the end.

## Context
Plan step 12: "WebSockets send queue lengths and signal states. *Done when:* dashboard values
update while SUMO runs." CLAUDE.md also requires that live WebSocket messages and
recorded-replay data use **the same schema**, so a browser demo mode can later replay a
recorded run without a server. No existing contract carries signal states or a whole-network
snapshot: `TrafficObservation` covers one lane and one interval, and `SignalDecision` is a
controller's output, not the signal's current state.

## Proposal

### 1. New contract `SimulationUpdate` 1.0.0
One message is a snapshot of the whole network after a simulation step, or after a status
change such as pause. Field names and units reuse the existing contracts.

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | `"1.0.0"` | |
| `run_id` | uuid | |
| `sequence` | integer ≥ 0 | Message number within the run; increases by 1 per message, with no gaps in the replay file |
| `status` | SimulationRun 1.1.0 status enum | Run status when the message was produced |
| `step` | integer ≥ 0 | Completed simulation steps |
| `simulation_time_s` | number ≥ 0 | Seconds from run start (never wall-clock) |
| `intersections[]` | array | One per signalized intersection (below) |
| `lanes[]` | array | One per observed incoming lane (below) |
| `totals` | object | Run counters (below) |

`intersections[]`, one per signalized intersection (all fields required, no others):
- `intersection_id`: string, length ≥ 1.
- `phase_index`: integer ≥ 0, SUMO's current phase index.
- `signal_state`: string matching `^[GgyYrRuoOs]+$`, SUMO's state, one character per signal link.
- `time_in_phase_s`: ≥ 0.
- `remaining_s`: ≥ 0, until SUMO's next scheduled switch.

`lanes[]`, the same meanings and units as `TrafficObservation`, for the interval ending at
`simulation_time_s`:
- `lane_id`
- `intersection_id`
- `vehicle_count`: integer ≥ 0.
- `queue_length_vehicles`: integer ≥ 0.
- `mean_speed_mps`: ≥ 0.

`totals`:
- `departed_vehicles`, `completed_vehicles`, `teleports_started`, `colliding_vehicles`:
  integers ≥ 0.
- `average_completed_waiting_time_s`: number ≥ 0, or `null` until a trip completes.

Unknown fields are rejected, as in every contract. Some domain rules can't be written in JSON
Schema, so producers and tests check them instead:
- each lane's queue ≤ its vehicle count;
- completed ≤ departed;
- every lane's intersection is listed in `intersections[]`;
- ids are unique within a message.

`phase_index` is an integer index, deliberately not `SignalDecision.phase_id` (a string with
no defined mapping yet). Mapping the two is left to the optimization steps.

**Size:** about 2 KB for the 3-intersection corridor and about 7 KB for a 3 x 4 grid.

### 2. Transport: `GET /v1/runs/{run_id}/live` (WebSocket, server push only)
- **On connect** to a run that is live in this API process: send the latest update straight
  away, if there is one, then each new one.
- **Rate limit:** at most 10 messages per second per client, and the latest update wins.
  Slow clients skip intermediate updates on the wire; the replay file still has every one.
- **Pause, resume and stop** each publish an update carrying the new status, with the same
  snapshot and the next `sequence`.
- **When the run ends:** send the final update (terminal status), then close with code 1000.
- **Errors:**
  - unknown run: close code 4404;
  - run exists but isn't live in this process (not started yet, finished, or owned by another
    process, per decision 0006): close code 4409 with a reason.

  Live-only for now; serving finished runs from their replay file is later work.
- Messages the client sends are ignored.

### 3. Replay file: `updates.jsonl` in every run directory
- Every `SimulationUpdate`, in `sequence` order, one JSON object per line, flushed each step.
- The same schema as the WebSocket messages; nothing else is added.
- Written by both API runs and CLI runs (`python -m traffic_simulation`).
- Not stored in PostgreSQL (no table yet). A browser demo mode can play it back later.

### 4. Who builds the updates
`traffic_simulation` builds each update in memory from what the runner already has after a
step: lane values, SUMO signal phase, state and timings, and counters. So the control loop
never reads the database (CLAUDE.md). The API publishes those in-memory updates to its
WebSocket clients.

## Compatibility and rollout
- **Purely additive:** a new schema at 1.0.0, a new endpoint and a new file. Nothing else
  changes version, and existing producers and consumers are untouched.
- **Fixtures:** synthetic `SimulationUpdate.json` (corridor, running) and
  `SimulationUpdate.final.json` (completed). The contract tests cover them automatically.
- **Producer:** `traffic_simulation` (CLI and the API's runs).
- **Consumers:**
  - the API's WebSocket endpoint;
  - the dashboard (Overview and Network pages switch from placeholder to live data when
    connected to a run);
  - a future replay/demo mode.
- The frontend gets a TypeScript mirror of the schema, like `src/contracts.ts`.

## Acceptance tests
1. Contract tests: fixtures valid, unknown fields and bad signal states rejected.
2. Simulation: with real SUMO, the CLI writes `updates.jsonl` with one valid update per step and
   consecutive `sequence` numbers, and its lane values equal that step's observations.
3. API with a fake backend:
   - WebSocket clients receive updates with increasing `sequence`;
   - pause and resume push status changes;
   - the final message is terminal and the socket closes with 1000;
   - unknown and non-live runs close with 4404 and 4409;
   - the rate limit holds.
4. API with real SUMO: values change between WebSocket messages while the run is going.
5. Every message received over the WebSocket also appears unchanged in the run's
   `updates.jsonl`: the same schema, the same content.
6. Browser: the dashboard's numbers, signal heads and map colours change while a real SUMO run
   is going.

## Alternatives considered
- **Reuse TrafficObservation rows on the socket.** Rejected: it has no signal state, and it's
  one message per lane, not one per step.
- **Server-Sent Events.** Simpler, but the plan names WebSockets, and step 13's controls can
  share the same connection later.
- **Polling the database from the browser.** Rejected: it adds latency, and live data would
  depend on the ingestion pipeline.

## Implementation notes
- **Producer:** `traffic_simulation.live.LiveUpdates`, called from a new `Runner.after_step`
  hook after the step's state is final, so the last update of a completed run already says
  `completed`. It also checks the domain rules above before publishing.
- **API:** each started run has a `LiveHub`. Updates are written to `updates.jsonl` first and
  then fanned out, so every message a client receives is in the replay file. Each client holds
  only the latest update, and the sender waits 0.1 s between sends. A failed run publishes a
  terminal `failed` update before its files close.
- **Latest wins applies to status messages too.** A client can receive the next step's update
  instead of the resume message when the run moves on within 0.1 s. The replay file always has
  both, which the tests check there.
- **Dashboard:** `?run=<run_id>` (or the header's "Run id to watch live" box) connects the
  Overview and Network pages to the WebSocket. The Vite dev server proxies `/v1` and the
  WebSocket to the API (`TRAFFIC_API_URL`, default `http://127.0.0.1:8000`).
- **A bug found in the browser:** React's development mode opens a socket and closes it at
  once. For an unknown run, the server's close then hit an already-closed socket, and an
  exception reached the log. Closing now tolerates a client that has already left (with a
  regression test).

All six acceptance tests are implemented. In the browser, a real `medium` run showed changing
vehicle counts, queues, signal heads, chart and map colours. Pause, resume and stop were
reflected within one update, and an unknown run id showed "Run not found".
