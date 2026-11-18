# Agent development agreement

Read this file, docs/architecture.md, docs/interfaces.md, relevant decisions, and
packages/contracts/schemas before coding. The current task scope takes precedence.

## Ownership
| Owner | Owned paths |
| --- | --- |
| Frontend | apps/frontend/ |
| API | apps/api/ |
| Simulation | services/simulation/, infrastructure/simulation/ |
| Ingestion | services/ingestion/ |
| Forecasting | services/forecasting/ |
| Optimization | services/optimization/ |
| Data | database/ |
| Platform | infrastructure/ excluding simulation/, root tooling and dependency files |
| Maintainer / Contracts | packages/contracts/, docs/, AGENTS.md, cross-module tests/ |

Get approval before editing outside assigned paths. Root lockfiles are Platform-owned;
coordinate dependency updates. Put unit tests inside the owned module. Do not overwrite
another agent's changes. Delegate only when the user authorizes agent delegation.

## Git isolation
Work on a dedicated branch or worktree, never directly on main. Use names such as
simulation/runner or frontend/dashboard. After a baseline commit, create an isolated
checkout with `git worktree add ../traffic-ai-simulation -b simulation/runner`.
Use separate virtual environments and generated outputs per worktree. Check git status
before edits and before handoff. Do not reset, clean, rebase, or force-push others' work.
Keep changes small and independently mergeable; no implicit commits or remote publishing.

## Shared contracts
JSON Schemas are authoritative. Before changing packages/contracts/, propose fields,
units, compatibility, fixtures, producer/consumer impact, and version migration in a
decision record. Obtain explicit maintainer approval and affected module review first.
Never silently alter shared APIs. Consumers reject unsupported versions. Since unknown
fields are rejected, even adding fields requires a coordinated schema/version rollout.
Use contract-valid fixtures for unfinished dependencies; label fixtures as synthetic.

## Validation and handoff
Add and run meaningful unit and contract tests. Validate time units and domain invariants
at boundaries. Run module tests plus affected root tests. Never claim integration success
without real services and integration tests. Report changed files, commands, results,
contract changes, and blockers. Do not commit secrets or install system-wide software.
