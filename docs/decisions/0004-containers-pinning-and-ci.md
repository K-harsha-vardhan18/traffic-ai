# 0004 — Containers, version pinning and CI

Status: accepted 2026-12-01 (user-approved work item "step 8").

## Context
Plan step 8 requires that a new developer can launch the services reproducibly. CLAUDE.md
requires a pinned SUMO version, everything runnable via Docker Compose, and CI from Phase 1.

## Decision
- **One Dockerfile, three targets** (`infrastructure/Dockerfile`, base
  `python:3.12.10-slim-bookworm`, matching the verified local CPython 3.12.10):
  - `api`: FastAPI only.
  - `worker`: SUMO plus the simulation, ingestion and migration code.
  - `test`: the worker plus test dependencies.
- **Pinning:** `constraints.txt` holds exact versions for every Python package, taken from the
  verified environment. SUMO comes from the official `eclipse-sumo==1.28.0` wheel, the same
  release as `traci`/`sumolib` 1.28.0. The six Debian libraries the SUMO binaries need come
  from the pinned bookworm base. The build fails unless `ldd` finds every library and both
  binaries report 1.28.0.
- **Compose** (project name `traffic-ai`): `postgres` → `migrate` (one-shot) → `api` by default;
  `simulate` (profile `sim`: live ingestion via a separate follower process) and `test`
  (profile `test`). Host ports are loopback-only. PostgreSQL defaults to 5433 to avoid a
  local PostgreSQL service on 5432.
- **CI** (`.github/workflows/ci.yml`) runs the same Compose commands: the full Python suite
  in the `test` image (it fails on any skipped test), a stack smoke test (API health plus a
  60 s simulation ingested live, expecting 720 rows), and the Node contract tests plus the
  frontend build.

## Consequences
- The Linux container reproduces the Windows host run exactly
  (medium, seed 42: 647 departed, 355 completed, 75.2676 s mean wait).
- Upgrading SUMO means changing `eclipse-sumo`, `traci` and `sumolib` together, rebuilding,
  and re-running everything. Results are only comparable within one SUMO version.
- Debian package versions follow the base image tag rather than being pinned individually.
  The base tag is not pinned by digest, and the GitHub Actions are pinned by major version,
  not by commit SHA. Tighten both before any release.
- The CI workflow first ran on GitHub on 2026-12-02 (commit `08b4fa6`) and passed: both jobs
  and every step (https://github.com/K-harsha-vardhan18/traffic-ai/actions/runs/46740040347). Before that, its steps had only been run locally from a fresh clone.
- Containers are headless. Use a host SUMO install for `--gui`.
