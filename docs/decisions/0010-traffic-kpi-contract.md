# 0010 — Traffic KPI contract and charts per intersection

Status: **accepted** 2026-12-11 (approved by the maintainer: "Approve, build it").
Implemented on branch `feature/traffic-charts`; see "Implementation notes" at the end.

## Context
Plan step 15: "Build traffic charts — queue lengths, arrival rates, waiting-time trends.
*Done when:* selecting an intersection updates its charts." Step 14 (decision 0009) computes
these numbers per window in `kpis.json`, but only CLI runs write that file, and nothing
serves it to the browser. The live `SimulationUpdate` stream has per-step queues, but not
arrivals or delay.

## Proposal

### 1. New contract `TrafficKpis` 1.0.0
This is the decision 0009 report (`KpiCollector.report()`) with three identifying fields
added. The field names, units and definitions are unchanged from decision 0009.

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | `"1.0.0"` | |
| `run_id` | uuid | |
| `simulation_time_s` | number ≥ 0 | Simulated time the report covers up to |
| `window_s` | number > 0 | Window length |
| `step_length_s` | number > 0 | |
| `windows[]` | array | Ordered by `index`. The last one may be `partial` |
| `still_on_approach` | integer ≥ 0 | Vehicles whose delay is not finished yet |

Each window has:
- `index`, `start_s`, `end_s`, `duration_s` and `partial`;
- `lanes[]`, `approaches[]` and `intersections[]`, with exactly the per-entity fields
  `kpis.json` has today;
- `network`.

Some fields can be null: `mean_delay_s` is `null` when no vehicle cleared the approach or
intersection in that window. Unknown fields are rejected, as in every contract.

Producers and tests check these rules, which JSON Schema can't express:
- `end_s − start_s = duration_s ≤ window_s`;
- windows are contiguous;
- each queue maximum ≥ its mean;
- every approach's and lane's intersection is listed in `intersections[]`.

**Size:** about 7 KB per window for the 3-intersection corridor (12 lanes), so about
430 KB for a one-hour run at 60 s windows. The API compresses responses over 4 KB with gzip,
which shrinks JSON roughly tenfold. (The first estimate here, 1 KB per window, was too low.)

### 2. Producers
- **CLI runs:** `kpis.json` gets the three new fields, so it is a `TrafficKpis` document,
  validated before it is written. The default window stays 300 s (`--kpi-window`).
- **API runs** (decision 0006) also collect KPIs and write `kpis.json` before `summary.json`,
  the same protocol as the CLI. Their window is `TRAFFIC_KPI_WINDOW_S`, default **60 s**, so
  charts get a point every simulated minute.

### 3. `GET /v1/runs/{run_id}/kpis`
- **Live in this API process:** the collector's current report, taken under the step lock.
  The last window is partial.
- **Otherwise,** if `<runs_dir>/<run_id>/kpis.json` exists: that file.
- **Unknown run:** 404.
- **Run with no KPIs yet,** or one owned by another process: 409 with a reason.

### 4. Dashboard: Analytics page
The "coming soon" card is replaced with:
- an **intersection selector**, kept in the URL as `?intersection=J2` next to `?run=`;
- three charts for the selected intersection, one point per window:
  - **queue length:** mean and max (veh);
  - **arrival rate vs throughput** (veh/h);
  - **mean delay** (s/veh);
- per-approach numbers for the latest complete window.

Data sources:
- **No `?run=`:** a sample `TrafficKpis` report recorded from a real 600 s `medium` run
  (`apps/frontend/src/data/kpis-sample.json`), labelled as a sample on the page. This replaces
  the synthetic fixture first proposed: real numbers make better example charts.
- **A run:** fetched once, then refetched every 5 s while the run is running or paused.
  Finished runs can be charted too, not only live ones.
- The Runs page links each run to its analytics.

The series are built by a pure function, `intersectionSeries(kpis, id)`. Node tests run it on
the fixture, and a browser check confirms that selecting a different intersection redraws
the charts.

## Compatibility and impact
- **New schema only;** no existing contract changes version.
- **Fixtures:** `packages/contracts/fixtures/TrafficKpis.json`, a real 2-window corridor
  report labelled as a sample.
- **`kpis.json`:** the file gains three fields. Nothing consumes it yet besides tests.
- **Consumers** reject other `schema_version` values (`TrafficKpis` 1.0.0 only).
- **Database:** none. KPIs come from the run directory or from memory, and storing them in
  PostgreSQL is left to later evaluation work.
- **Owners touched:**
  - contracts: the new schema and fixture;
  - Simulation: report fields and validation;
  - API: collector, endpoint and setting;
  - Frontend: Analytics page and Runs link;
  - tests.

## Alternatives considered
- **Adding KPI windows to `SimulationUpdate`:** this would change a published contract and
  send repeated data 10 times a second. Polling a 60 KB document every 5 s is simpler.
- **Charting only the live per-step queues:** that gives no arrival rates or delay, and
  nothing for finished runs.

## Implementation notes
- **Contract:** `packages/contracts/schemas/TrafficKpis.schema.json`; fixture
  `fixtures/TrafficKpis.json` is a real 120 s corridor report with a placeholder run id.
- **Simulation:**
  - `KpiCollector.document(run_id)` returns the checked document;
  - `check_kpis()` enforces the domain rules;
  - `kpi_validator()` checks the schema.
  - The CLI validates `kpis.json` before writing it, and still writes `summary.json` if that fails.
- **API:**
  - `ManagedRun` feeds a `KpiCollector` from the same `after_step` hook as live updates;
  - `kpi_document()` reads it under the step lock;
  - `kpis.json` is written before `summary.json`.
  - Endpoint: `GET /v1/runs/{run_id}/kpis`.
  - Setting: `TRAFFIC_KPI_WINDOW_S`, default 60, also in `infrastructure/compose.yaml`.
  - Gzip: `GZipMiddleware(minimum_size=4096)`.
- **Frontend:**
  - `pages/Analytics.tsx`, `components/KpiChart.tsx`, and `live/useKpis.ts` (5 s refresh
    while running or paused, plus one final fetch);
  - `data/kpis.ts` builds the series. Its imports are type-only, so Node runs it directly
    (`--experimental-strip-types`);
  - the Runs page has a **Charts** link per started run.
- **Tests:**
  - `services/simulation/tests/test_kpis.py`: document validity, domain checks, and a real
    SUMO report validated against the schema;
  - `apps/api/tests/test_kpis_api.py`: 404/409, live report with a partial window, the
    `kpis.json` handover, gzip;
  - `tests/test_api_simulation.py`: real SUMO run over HTTP, KPIs for J1–J3;
  - `tests/frontend-kpis.test.mjs`: selecting an intersection yields exactly its numbers;
    J1, J2 and J3 differ; the approach table skips a partial window; null delay stays null.
- **Browser check (plan "Done when"):**
  - **Sample data:** selecting J2 instead of J1 changed every chart and figure: mean queue
    39.1 → 60.4 veh, mean delay 57.8 → 95.8 s.
  - **Live 900 s `medium` run:** the charts grew a point per simulated minute, every 5 s.
  - **After the run was stopped:** the page showed the run's `kpis.json`.
  - **Runs from before step 15:** they have no `kpis.json`, and the page says so.
