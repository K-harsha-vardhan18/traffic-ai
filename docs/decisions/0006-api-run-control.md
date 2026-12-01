# 0006 — How the API controls simulation runs

Status: accepted 2026-12-02 (user-approved work item "start step 9").

## Context
Plan step 9: "FastAPI simulation endpoints — start, pause, resume, stop. *Done when:* commands
work over HTTP." `docs/interfaces.md` already proposed the endpoints, and decision 0005 added
pause and resume to the contracts. What was still open: which process runs SUMO for an
API-started run, how commands reach it safely, and how its data reaches PostgreSQL.

## Decision
- **Endpoints** (payloads are the shared contracts):
  - `POST /v1/runs`: SimulationRun with status `created`. Returns 201, or 200 for an identical
    repeat. `scenario_id` must be a registered scenario; seed, duration and step length
    override the scenario's own values.
  - `GET /v1/runs/{run_id}`: the stored SimulationRun.
  - `POST /v1/runs/{run_id}/commands`: SimulationCommand. Returns 202 with the run as it is
    after the command.
  - Errors: 404 unknown run, 409 invalid state or reused `command_id`, 422 invalid payload,
    503 database not configured or unreachable.
- **In-process runs.** The API process owns each run it starts. SUMO is still a separate
  process; the API drives it from two daemon threads per run:
  - a step loop, which writes the same run directory as the CLI (`metadata.json`,
    `observations.jsonl`, `summary.json`) under `TRAFFIC_RUNS_DIR/<run_id>/`;
  - the existing live follower (`traffic_ingestion.follow_run`), which stores the rows.
  So PostgreSQL writes stay off the step loop, as CLAUDE.md requires. No broker and no
  extra service are needed.
- **Command safety.** Each run has a step lock. A command applies its transition to the
  runner while holding that lock, so it can never interleave with a SUMO step, and only then
  stores the new status (decision 0005). If storing a pause or resume fails, the runner
  transition is undone. Commands for one run are serialized, and a repeated `command_id` is
  answered without acting again.
- **Pacing.** `TRAFFIC_SIM_SPEED` sets simulated seconds per wall-clock second: default 10, and
  0 means as fast as possible. Pacing only adds waits between steps, so results are unchanged.
  It gives the dashboard (steps 12–13) something watchable, and gives users time to pause.
- **Limits.** `TRAFFIC_MAX_ACTIVE_RUNS` (default 1) caps concurrent SUMO runs; starting one
  more is a 409. When the API shuts down it stops its active runs, and they are stored as
  `cancelled`.
- **Docker.** The `api` image is now built on the worker image, because it needs SUMO 1.28.0.

## Consequences
- **Runs belong to the process that started them.** Pause, resume and stop of a run this API
  process did not start (for example a CLI or `simulate` run, or a run from before an API
  restart) is a 409, "not controlled by this API process". A `created` run can still be
  started or stopped by any API process.
- **Command ids are kept in memory.** Repeating a `command_id` is idempotent only within one
  API process lifetime. That matches run ownership, because the run would not survive a
  restart either.
- **One API process.** Several API replicas would each own their own runs. Scaling out needs
  a shared run owner, such as a worker queue; that is out of scope until it is needed.
- **Live observations.** A follow-up step can read the follower's rows, or the in-memory
  runner, for the WebSocket stream (step 12).
