# 0005 — Pause and resume in the run contracts

Status: **accepted** 2026-12-01 (approved by the maintainer: "Approve, implement it").
Implemented on branch `contracts/pause-resume-proposal`; see "Implementation notes" at the end.

## Context
Plan step 9 ("FastAPI simulation endpoints — start, pause, resume, stop. *Done when:* commands
work over HTTP") and step 13 (start/pause from the browser) need pause and resume. The
simulation runner already supports them in memory (`Runner.pause()` / `Runner.resume()`,
covered by `test_pause_resume_completion`). The shared contracts do not:

- `SimulationCommand` 1.0.0: `action` is `start | stop`.
- `SimulationRun` 1.0.0: `status` is `created | running | completed | failed | cancelled`.
  `test_invalid_run_status_is_rejected` asserts that `paused` is rejected today.

Because unknown values are rejected, adding enum values is a breaking change for any 1.0.0
consumer, so it needs a version change and a coordinated rollout.

## Proposal

### 1. Contract changes (minor version, per schema)
| Schema | Change | New version |
| --- | --- | --- |
| `SimulationCommand` | `action` enum adds `pause`, `resume` | 1.1.0 |
| `SimulationRun` | `status` enum adds `paused` | 1.1.0 |
| `TrafficObservation`, `TrafficForecast`, `SignalDecision` | none | stay 1.0.0 |

- `schema_version` stays a `const` in each schema (`"1.1.0"`), and `$id` becomes
  `urn:traffic-ai:<Name>:1.1.0`. No other fields change. Units and existing fields are unaffected.
- Contracts become **versioned per schema** instead of one package-wide version. The
  contracts README and `docs/interfaces.md` say so.
- Why minor and not major: every valid 1.0.0 payload of these two schemas is a valid 1.1.0
  payload once its version field is relabelled. Nothing is removed or redefined.

### 2. Lifecycle (normative)
```
created ──start──▶ running ──pause──▶ paused
   │                 │  ▲               │
   │                 │  └────resume─────┘
   │                 ├──▶ completed        (only from running)
   ├──▶ failed ◀─────┼──────────────────────┤
   └──▶ cancelled ◀──┴── stop ──────────────┘
```
Allowed status transitions:

| From | To |
| --- | --- |
| created | running, failed, cancelled |
| running | paused, completed, failed, cancelled |
| paused | running, failed, cancelled |
| completed / failed / cancelled | none (terminal) |

- A paused run cannot complete; it must be resumed first. This matches the runner, where
  `step()` does nothing while paused.
- `stop` on a paused run cancels it (the runner already allows this).

### 3. Command semantics (adds to `docs/interfaces.md`)
- `pause` is valid only when the run is `running`, and `resume` only when it is `paused`.
  Otherwise the API returns **409**. This uses the error codes already proposed.
- Repeating the same `command_id` with the same contents stays idempotent, and returns 202
  even if the run has since moved on. A new `command_id` asking for the current state
  (pause on a paused run) is a 409, not a silent no-op, so clients see their mistake.
- **Pausing must not change results.** Pause freezes simulation time; it is not a wall-clock
  wait inside SUMO. A run paused and resumed any number of times must produce byte-identical
  `observations.jsonl` and identical summary metrics to the same scenario and seed run
  straight through. This is required for CLAUDE.md "same seed + config ⇒ identical results".
- Order of authority: the API applies the transition to the in-memory runner first, then
  persists the new status. Commands for one run are serialized. So a stored `paused` always
  means the runner really is paused, and a pause can't race with completion.

### 4. Version compatibility for consumers
- **Producers** in this repo (the API when it exists, and `traffic-ingestion follow`, which
  registers runs) emit 1.1.0 from the same change.
- **Ingestion input** accepts `SimulationRun` 1.0.0 and 1.1.0. A 1.0.0 payload is checked
  against the 1.0.0 status set (so `paused` labelled 1.0.0 is rejected), then relabelled to
  1.1.0. This keeps existing `register-run --file` JSON working. Any other version is
  rejected, as today.
- **Stored rows:** existing `simulation_runs` rows keep `schema_version = '1.0.0'`. Reads
  return them as 1.1.0, which is lossless because 1.0.0 statuses are a subset.
- `SimulationCommand` has no persisted data and no consumer yet, so it moves straight to 1.1.0.

## Producer / consumer impact (everything that must change together)
| Owner | File | Change |
| --- | --- | --- |
| Contracts | `packages/contracts/schemas/SimulationCommand.schema.json`, `SimulationRun.schema.json` | enums, `const`, `$id` |
| Contracts | `packages/contracts/fixtures/` | update both fixtures to 1.1.0. Add synthetic fixtures `SimulationCommand.pause.json` and `SimulationRun.paused.json`. |
| Contracts | `tests/contracts.test.mjs` | iterate over all fixtures per schema, not just the one with the same name. Add a check that a 1.1.0-only value labelled 1.0.0 fails. |
| Contracts | `packages/contracts/README.md`, `docs/interfaces.md` | per-schema versions, lifecycle, command rules |
| Data | `database/migrations/0003_run_paused_status.sql` (new) | `simulation_runs` checks: `status` adds `'paused'`; `schema_version IN ('1.0.0','1.1.0')`. Additive and reversible. |
| Ingestion | `contracts.py`, `validation.py` | per-schema supported versions, 1.0.0 → 1.1.0 upcast, `RUN_STATUSES` adds `paused` |
| Ingestion | `repository.py` | `ALLOWED_STATUS_TRANSITIONS` as in section 2. Reads relabel 1.0.0 rows. |
| Ingestion | `follow.py` | registers runs as 1.1.0. **Idle timeout must not fail a paused run:** before marking a run failed, re-read its stored status. While it is `paused`, reset the idle clock instead. Without this, a pause longer than `--idle-timeout` would wrongly mark the run failed. |
| Ingestion | `tests/test_validation.py` and others | `paused` is now accepted for 1.1.0 and rejected when labelled 1.0.0; transition tests; follower-while-paused test |
| Simulation | none | runner already supports pause/resume. Determinism test added (see below). |
| API | (step 9) | implements the endpoints against 1.1.0 |

## Acceptance tests (the change is done when these pass)
1. Contract tests: every fixture is valid, `pause`/`resume`/`paused` are accepted at 1.1.0,
   the same values labelled 1.0.0 are rejected, and unknown fields and actions are still
   rejected.
2. Ingestion: the 1.0.0 → 1.1.0 upcast; the transition table, both allowed and rejected
   moves (for example `paused → completed` is rejected); migration 0003 applies on a
   database that has 1.0.0 rows.
3. Follower: a run with stored status `paused` for longer than the idle timeout is not
   marked failed, and is ingested to completion after resume.
4. Simulation (real SUMO): `medium`, seed 42, paused and resumed at least twice, gives
   observations byte-identical to an uninterrupted run (647 departed, 7,200 rows).
5. The full Python and Node suites pass, in Docker, with no skips.

## Alternatives considered
- **Keep pause out of the contracts, as an API-only flag.** Rejected. `GET /v1/runs/{id}`
  returns a `SimulationRun`, so the UI and the follower would need a second, untyped source
  of truth for "paused".
- **Major bump (2.0.0).** Not needed: nothing is removed or redefined, and every consumer is
  in this repository.
- **Allow `schema_version` to be `1.0.0 | 1.1.0` inside one schema.** Rejected. It would make
  `paused` labelled 1.0.0 valid unless the schema adds conditional rules. A single `const`
  per version plus an explicit upcast in the consumer is simpler and stricter.

## Out of scope
The HTTP endpoints themselves, the process model (how the API owns a SUMO run), WebSocket
messages, and authentication. These belong to steps 9 and 12 and their own records.

## Implementation notes
Two details settled while implementing, both inside the approved scope:
- **Status updates write 1.1.0.** `update_run_status` sets `schema_version = '1.1.0'` along with
  the new status. A row stored as 1.0.0 keeps that label until its status next changes; a
  legacy running run can therefore be paused without a stale 1.0.0 label.
- **Extra database guard.** Migration 0003 also adds `simulation_runs_status_matches_version`, so
  the database itself rejects a row labelled 1.0.0 with status `paused`.

All five acceptance tests are implemented. The real-SUMO test pauses `medium` (seed 42) three
times (after step 1, mid-run, and just before the final step), requests steps while paused, and
waits in wall-clock time; observations and summary match the uninterrupted run exactly.
