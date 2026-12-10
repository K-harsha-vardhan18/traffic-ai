# 0008 — Run controls in the browser: controller on SimulationRun, scenario catalogue, run list

Status: **accepted** 2026-12-09 (approved by the maintainer: "Approve, build it").
Implemented on branch `feature/run-controls`; see "Implementation notes" at the end.

## Context
Plan step 13: "Add simulation controls — scenario selection, controller selection, start/pause.
*Done when:* a user can start and observe a simulation from the browser." Today:
- **A run can't say which controller it uses.** `SimulationRun` 1.1.0 carries `scenario_id`,
  `seed`, `duration_s` and `step_length_s`; the controller comes only from the scenario YAML.
  A controller dropdown would have nothing to send, and stored runs don't record the
  controller, which the evaluation in steps 22 and 28 has to compare.
- **The browser can't discover scenarios or controllers.** It would have to hard-code
  `low`/`medium`/`high` and `fixed_time`, which drifts as soon as one is added.
- **The browser can't list runs.** The Runs page still shows placeholder rows.

## Proposal

### 1. `SimulationRun` 1.2.0: add `controller_type`
- New required field `controller_type`: a string, length ≥ 1. It's the registered controller
  name (`traffic_simulation.controllers.CONTROLLERS`, today only `fixed_time`).
- It's deliberately not an enum in the schema, so registering a controller (Max-Pressure,
  actuated, predictive) doesn't need another schema version. The API and the simulation reject
  unregistered names with a 422.
- It overrides the scenario's `controller.type`. The scenario's interval and min/max green
  still apply.
- It joins the immutable run configuration: re-registering a run with a different controller
  is a 409, like a different seed.
- `$id`/`schema_version` move to 1.2.0. No other field changes.

**Compatibility:**
- **Old payloads:** 1.0.0 and 1.1.0 payloads are upcast to 1.2.0 with
  `controller_type = "fixed_time"`. That's exact, not a guess: `fixed_time` was the only
  registered controller before this version, so every existing run used it. The 1.0.0 status
  rule from decision 0005 still applies.
- **Database (migration 0004):**
  - `simulation_runs.controller_type text NOT NULL DEFAULT 'fixed_time'`, filling existing rows
    by the same argument;
  - `schema_version` accepts 1.0.0, 1.1.0 and 1.2.0;
  - `paused` is allowed for 1.1.0 and 1.2.0 rows;
  - status updates write 1.2.0, as before.
- **Producers:**
  - the API stores the requested controller;
  - `traffic-ingestion follow` takes it from the run's `metadata.json`, which already records
    `config.controller.type`.

### 2. New contract `ScenarioCatalog` 1.0.0 and `GET /v1/scenarios`
This is what the browser needs to build the run form. Every field is required, and no others
are allowed.

`scenarios[]`, one entry per registered scenario:
- `scenario_id`: string; the registry name, used as `SimulationRun.scenario_id`.
- `description`: string.
- `network_id`: string.
- `intersections`: integer ≥ 1.
- `demand_vph_per_entry`: number > 0.
- `seed`: integer ≥ 0.
- `duration_s`: number > 0.
- `step_length_s`: number > 0.
- `controller_type`: string; the scenario's default.

`controllers[]`, one entry per registered controller:
- `controller_type`: string.
- `description`: string.

Plus `schema_version` `"1.0.0"`.

The catalogue is read-only and built from the scenario registry and the controller registry at
request time, so a new YAML file or controller shows up without frontend changes.

### 3. `GET /v1/runs`: recent runs (existing contract)
- Returns `{"runs": [SimulationRun 1.2.0, …]}`, newest first, using the stored runs (ingestion's
  `list_runs`).
- Query parameters: `status`, `limit` (1–200, default 50).
- Each run also needs to say whether this API process controls it (decision 0006), so the
  browser knows when pause and stop are possible. That flag isn't part of `SimulationRun`, which
  rejects unknown fields, so it travels as a separate `"live_run_ids": [uuid, …]` array next to
  `runs`. That keeps the contract untouched.

### 4. Browser behaviour (no contract)
- **Runs page:** a "New run" form (scenario, controller, seed, duration, defaulting from the
  catalogue) whose button creates the run, starts it and opens the live dashboard
  (`/?run=<id>`). Below it, the run list from `GET /v1/runs`, with "Watch" for live runs.
- **Header while watching a live run:** Pause / Resume / Stop buttons sending SimulationCommands.
  It shows the API's error message on a 409, such as a run started by another process.
- **Without the API:** the page says the API isn't reachable instead of showing placeholder
  runs.

## Impact (files that change together)

| Owner | Change |
| --- | --- |
| Contracts | `SimulationRun` 1.2.0 schema and fixtures; new `ScenarioCatalog` schema and fixture; README version table |
| Data | `database/migrations/0004_run_controller_type.sql` |
| Ingestion | `RUN_SCHEMA_VERSION` 1.2.0, the upcast of 1.0.0 and 1.1.0, `controller_type` in storage, reads and immutable fields; the follower's run payload |
| Simulation | none (the scenario loader already accepts a `controller_type` override) |
| API | `controller_type` in run creation and `config_for`; `GET /v1/scenarios`; `GET /v1/runs` |
| Frontend | catalogue and run-list clients, the New run form, run list, header controls; `contracts.ts` mirrors |
| Docs | `docs/interfaces.md`, the API and frontend READMEs, `CLAUDE.md` |

## Acceptance tests
1. Contract tests: the new and changed fixtures are valid; a missing `controller_type` and
   unknown catalogue fields are rejected.
2. Ingestion:
   - 1.0.0 and 1.1.0 payloads are upcast with `fixed_time`;
   - a different controller on re-registration is a 409;
   - migration 0004 applies on a database with 1.0.0 and 1.1.0 rows, which read back as
     `fixed_time`.
3. API:
   - an unregistered controller is a 422;
   - the controller reaches the run's effective config (`metadata.json`);
   - the catalogue lists every scenario YAML and every registered controller;
   - `GET /v1/runs` returns newest first with `live_run_ids`.
4. With real SUMO, a run created with an explicit `controller_type` completes, and its stored row
   and metadata agree.
5. Browser: the user creates and starts a run from the Runs page, lands on the live dashboard
   with values changing, and pauses, resumes and stops it from the header, all with real SUMO.

## Alternatives considered
- **Controller as a scenario variant** (`medium-fixed`, `medium-maxpressure`, …). Rejected: it
  multiplies YAML files by controllers and still leaves the controller implicit in stored runs.
- **Optional `controller_type`.** Rejected: every contract field is required, and an absent value
  would keep runs ambiguous for evaluation.
- **Hard-coding scenarios and controllers in the frontend.** Rejected: it drifts from the
  registries.

## Implementation notes
- **Catalogue sources:** `traffic_simulation.scenario.scenario_catalog()` reads each YAML file,
  including its `description`. `traffic_simulation.controllers.controller_catalog()` uses each
  controller class's first docstring line as its description.
- **Re-registering with an unregistered controller** is a 422 rather than a 409: the controller
  is checked against the registry before the stored run is compared. A different *registered*
  controller is a 409, which the ingestion tests cover.
- **Migration 0004** drops the column default after filling existing rows, so new rows must say
  which controller they use. A test applies 0001–0003, inserts 1.0.0 and 1.1.0 rows, then
  applies 0004 and reads them back as `fixed_time`. It also worked on the real demo database
  from step 12.
- **The dashboard placeholder** no longer carries `recentRuns`: the Runs page lists real runs.
- **Found in the browser and fixed:**
  - The queue chart gave two axis ticks the same React key when the largest queue was 1.
    That happens early in a live run and never with the placeholder data.
  - A visually hidden table header widened narrow pages.
  - The page kept its scroll position after "Start and watch". React Router's
    `ScrollRestoration` now resets it.

All five acceptance tests are implemented. In the browser, with real SUMO, a run was created and
started from the Runs page and opened live. It was paused, resumed and stopped from the header,
and the run list showed it (and the step 12 run) with `fixed_time`.
