# 0003 — Code-generated grid networks

Status: accepted 2026-12-01 (user-approved work item "Network generator").

## Context
CLAUDE.md requires networks to be generated from code, so the 3-intersection network
(step 2) and the 10+ intersection network (step 26) use the same generator. Until now the
corridor was hand-written plain XML.

## Decision
- `traffic_simulation.network.NetworkSpec` describes a regular `rows x columns` grid
  (spacing, arm and boundary lengths, lanes per direction, speed). The scenario's
  `network` block selects `generator: grid` and its parameters, plus an `id` label.
- The generator writes SUMO plain XML per run, and netconvert compiles it, as before.
  There is no pure-Python net.xml writer and no `netgenerate`. Keeping netconvert means
  connections and traffic light programs come from the same tool that compiled the
  original corridor.
- Names are stable and match the old corridor. For 1 x 3, the generated XML is
  byte-identical to the original files (kept as golden test fixtures), so recorded
  results reproduce exactly.
- Routes: W/E entries drive straight along their row. N/S entries go straight, or turn
  left/right at their first junction and then follow that row. This reproduces the
  corridor's route set in the same order.

## Consequences
- Step 26 needs only a new scenario (for example `rows: 3, columns: 4`). A 12-signal grid already
  runs in real SUMO in the test suite.
- The scenario format's `network` key changed from a string to a mapping. Format stays
  `traffic-ai/scenario@1` because the format was introduced the same day and never released.
- Not yet supported: irregular geometry, one-way streets, per-approach lane counts,
  configurable turning ratios. Each needs generator parameters and tests.
- `network.id` is the natural key for the `intersections`/`lanes` tables (migration 0002).
  Nothing populates them from the generator yet.
