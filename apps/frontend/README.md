# Frontend

Owner: Frontend. React 19 + TypeScript + Vite 7, styled with Tailwind CSS 4 (Vite plugin),
routing with React Router 7. Dependency versions are exact (see `package.json` and the
root `package-lock.json`).

```powershell
npm.cmd ci
npm.cmd run dev:frontend      # http://127.0.0.1:5173
npm.cmd run check:frontend    # TypeScript
npm.cmd run build:frontend    # production build in apps/frontend/dist
```

## Status: dashboard shell (plan step 10)
Pages: Overview, Network, Runs, Analytics (plus a not-found page). Everything shown is
**synthetic placeholder data** from `src/data/placeholder.json`, flagged in the header.

- `run`, `recentRuns` and `observations` follow the shared contracts (SimulationRun 1.1.0,
  TrafficObservation 1.0.0). `tests/frontend-placeholder.test.mjs` (part of
  `npm.cmd run test:contracts`) validates them against the JSON Schemas, so live data can
  replace them without changing the components.
- `signals`, `summary` and `queueHistory` are UI-only shapes until the live stream exists
  (step 12).
- `src/contracts.ts` mirrors the schemas by hand; the schemas stay authoritative.

Next: the road network view (step 11), live WebSocket updates (step 12) and run controls
(step 13), which will use the API's run endpoints.
