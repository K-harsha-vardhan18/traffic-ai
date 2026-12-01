# 0002 — YAML scenario configs and the Controller interface

Status: accepted 2026-12-01 (user-approved work item "Scenario + Controller").

## Context
Plan steps 13, 22 and 28 compare controllers on matched scenarios and seeds. CLAUDE.md
requires every simulation to be driven by a YAML scenario config and every controller to
implement one interface. Adding these after Phase 3 would force refactors.

## Decision
- **Scenario config** (`traffic-ai/scenario@1`, YAML): network, demand, seed, duration,
  step length, teleport setting and controller settings. Registered scenarios are packaged
  in `services/simulation/src/traffic_simulation/scenarios/<id>.yaml`. Parsing is strict.
  The effective config and the YAML's SHA-256 are written to each run's metadata.json.
  `scenario_id` in the SimulationRun contract is the registry name; API runs must only use
  registered names, not arbitrary paths.
- **Controller interface** (`traffic_simulation.controllers.Controller`): `reset(NetworkInfo)`
  once, then `decide(Snapshot) -> list[GreenDurationCommand]` every `interval_s`.
- **Safety model:** commands may only set the remaining duration of the current green
  phase, within [`min_green_s`, `max_green_s`]. Yellow and all-red phases always run as
  compiled. The runner validates every command before TraCI and fails the run on a
  rejected command.
- `fixed_time` (netconvert static programs, no commands) is the first registered controller.
  Results are identical to the pre-change runner.

## Consequences
- Optimization and forecasting code produces `GreenDurationCommand`s through a Controller
  subclass; it does not call TraCI directly.
- Acyclic phase selection (e.g. full Max-Pressure) is not yet expressible. Adding it
  needs a new command type plus explicit transition and clearance validation, recorded
  in a follow-up decision.
- `SignalDecision` (shared contract, `phase_id` + `duration_s`) is unchanged. Mapping
  in-process commands to persisted SignalDecision rows is future work.
- Only the `corridor-3` network exists. A code-generated, configurable network is the
  next open rule (CLAUDE.md) and will add network parameters to the scenario format.
