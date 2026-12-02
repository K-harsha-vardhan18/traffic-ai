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

## Status: dashboard shell (step 10) and network view (step 11)
Pages: Overview, Network, Runs, Analytics (plus a not-found page).

The Network page draws the road network in SVG (`src/components/NetworkMap.tsx`) from layouts
written by the simulation's generator (`src/data/networks/*.json`; see
`services/simulation/README.md`). One line per direction on each road, incoming lanes coloured
by queue; click or press Enter on an intersection for its details. The same component draws the
3-intersection corridor and a 3 x 4 grid preview.

Placeholder data: Everything shown is
**synthetic placeholder data** from `src/data/placeholder.json`, flagged in the header.

- `run`, `recentRuns` and `observations` follow the shared contracts (SimulationRun 1.1.0,
  TrafficObservation 1.0.0). `tests/frontend-placeholder.test.mjs` (part of
  `npm.cmd run test:contracts`) validates them against the JSON Schemas, so live data can
  replace them without changing the components.
- `signals`, `summary` and `queueHistory` are UI-only shapes until the live stream exists
  (step 12).
- `src/contracts.ts` mirrors the schemas by hand; the schemas stay authoritative.

Next: live WebSocket updates (step 12) and run controls (step 13), which will use the API's
run endpoints.
