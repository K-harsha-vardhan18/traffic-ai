# Frontend

Owner: Frontend. React 19 + TypeScript + Vite 7, styled with Tailwind CSS 4 (Vite plugin),
routing with React Router 7. Dependency versions are exact (see `package.json` and the
root `package-lock.json`).

```powershell
npm.cmd ci
npm.cmd run dev:frontend      # http://127.0.0.1:5173
npm.cmd run check:frontend    # TypeScript
npm.cmd run build:frontend    # production build in apps/frontend/dist
npm.cmd run build:demo        # the online demo in apps/frontend/dist-demo
```

## Status: dashboard shell (step 10) and network view (step 11)
Pages: Overview, Network, Runs, Analytics, Forecasts (plus a not-found page).

The Network page draws the road network in SVG (`src/components/NetworkMap.tsx`) from layouts
written by the simulation's generator (`src/data/networks/*.json`; see
`services/simulation/README.md`). One line per direction on each road, incoming lanes coloured
by queue; click or press Enter on an intersection for its details.

Congestion indicators (step 16, decision 0011): each intersection is green, yellow or red by its
longest incoming-lane queue (0–7, 8–15, 16+ vehicles; `src/data/congestion.ts`). Busy and
congested intersections get a halo on the map (congested ones pulse), and on the Overview a
badge and border. The lanes use the same three colours. The same component draws the
3-intersection corridor and a 3 x 4 grid preview.

Placeholder data: Everything shown is
**synthetic placeholder data** from `src/data/placeholder.json`, flagged in the header.

- `run`, `recentRuns` and `observations` follow the shared contracts (SimulationRun 1.1.0,
  TrafficObservation 1.0.0). `tests/frontend-placeholder.test.mjs` (part of
  `npm.cmd run test:contracts`) validates them against the JSON Schemas, so live data can
  replace them without changing the components.
- `signals`, `summary` and `queueHistory` are UI-only shapes; live runs fill the same view.
- `src/contracts.ts` mirrors the schemas by hand; the schemas stay authoritative.

## Forecasts (step 20)
The **Forecasts** page (`src/pages/Forecasts.tsx`, decision 0018) draws predicted and real arrivals per
approach from `GET /v1/runs/<run_id>/forecasts`, refreshed every 5 s while the run is live. Both lines are
placed at the time the forecast was for. `?intersection=` and `?horizon=` are kept in the address. Without
a run it shows `src/data/forecast-sample.json`, recorded from a real 1200 s `varied` run (seed 42).
`src/data/forecasts.ts` prepares the data and is tested by `tests/frontend-forecasts.test.mjs`.
`src/live/useRunReport.ts` fetches and refreshes the reports of this page and Analytics.

## Beat the AI (step 25a)
The page `/play` (`src/pages/Play.tsx`, decision 0027). `src/live/useGame.ts` prepares a round, follows its
WebSocket and fetches result and replay; `src/components/JunctionView.tsx` draws the junction on a canvas from the
cars' real positions; `src/data/game.ts` has the rest (movement between two seconds, tally), tested by
`tests/frontend-game.test.mjs`. The tally is in `localStorage` only.

## Browser demo (step 29)
`npm.cmd run build:demo` builds the dashboard for https://k-harsha-vardhan18.github.io/traffic-ai/ into `dist-demo`
(decision 0028): the same pages, with the recordings in `demo/` instead of the API. Try it with
`npx vite preview --mode demo --outDir dist-demo` in this folder.

- The import alias `#demo` is `src/demo` in this build and `src/no-demo` (nothing) otherwise, so the normal build has no
  demo code. `src/demo/data.ts` must not import pages, or the imports go round in a circle and the page stays blank.
- `src/data/player.ts` is the player's arithmetic (tested by `tests/frontend-demo.test.mjs`), `src/demo/store.ts` keeps
  which recording is open and where it is, `src/demo/files.ts` loads and unpacks the files.
- A new page also needs an entry in `PAGES` in `vite.config.ts`, so that its address opens directly (a test checks this).

## Run controls (step 13)
The **Runs** page reads `GET /v1/scenarios` for a **New run** form (scenario, controller, seed,
duration; defaults from the scenario). **Start and watch** creates the run, starts it and opens
the live dashboard. Below it, recent runs from `GET /v1/runs` (refreshed every 3 s) with
**Watch** for runs this API controls. While watching a live run, the header has **Pause** /
**Resume** and **Stop**; errors from the API (for example a 409) are shown next to them. Only
`fixed_time` is registered today; new controllers appear in the form automatically.

## Live mode (step 12)
Watch a run started through the API: paste its id into **Run id to watch live** in the header,
or open `/?run=<run_id>`. The dashboard opens `WS /v1/runs/<run_id>/live` (decision 0007) and
the Overview and Network pages switch to live values (header badge: Live, Run ended, or Not
live with the reason). The dev server proxies `/v1` and the WebSocket to the API at
`http://127.0.0.1:8000`; set `TRAFFIC_API_URL` to use another. `src/data/view.ts` maps both the
placeholder and live updates to one view, so the components do not care which is shown.

Next: run controls in the browser (step 13), using the API's run endpoints.
