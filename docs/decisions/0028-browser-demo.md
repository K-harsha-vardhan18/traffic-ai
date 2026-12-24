# 0028 — The browser demo: recorded runs on GitHub Pages

Status: **accepted** 2026-12-24 (approved by the maintainer, including the public website). No contract change.
Covers step 29: "Add a browser demo mode — load recorded results without a live SUMO backend. *Done when:* a visitor
can explore the dashboard without installing anything."

## Context
The dashboard needs the API, PostgreSQL and SUMO. Without them it shows synthetic placeholder numbers. Live
messages and `updates.jsonl` have the same format on purpose (decision 0007), so the pages can follow a file as they
follow a live run. The repository is public; GitHub Pages is not switched on.

## What was measured (15-minute runs, scaled to an hour, compressed)
| | Every second | Every 2 s | Every 2 s, one decimal |
| --- | ---: | ---: | ---: |
| `grid` (12 signals), an hour | 2.5 MB | 1.3 MB | 0.6 MB |
| `varied` (3 signals), an hour | 0.6 MB | 0.35 MB | 0.15 MB |

Forecasts add 0.5 MB (`grid`) and 0.1 MB (`varied`), loaded only on that page. Nine recordings of an hour are about
8 MB by this estimate (`grid-jam` was not measured). Unpacking an hour of `grid` (22 MB of JSON) took 0.35 s in Node on this
machine; a phone will be slower and is checked when building. One picture every 2 s never misses a yellow (3 s).

## Decisions

### 1. What a visitor can watch
Nine recordings of a full hour, three controllers on the same cars in each scenario:

| Scenario | Recordings | Shows |
| --- | --- | --- |
| `grid`, 12 signals | `predictive`, `actuated`, `fixed_time` | the AI's clearest win |
| `varied`, 3 signals | `predictive`, `actuated`, `fixed_time` | level with SUMO's actuated signals |
| `grid-jam`, 12 signals, overloaded | `predictive`, `webster`, `actuated` | the AI loses to Webster's fixed plan |

**The seed is not picked by hand.** It is the tuning seed on which the differences between the three controllers are
closest to their average over the ten tuning seeds: 2008 on `grid` and 2001 on `varied`; for `grid-jam` the same rule
is applied when building. Test seeds are never run again.

One hour can still mislead, so the average delay over the 20 test seeds (step 28) stands next to each scenario's recordings,
losses included, with a link to the report.

### 2. How it works
- `npm run build:demo` builds the same dashboard with another data source: files instead of the API. The files
  have the paths and formats of the API's answers (SimulationRun, SimulationUpdate, TrafficKpis, ForecastReport), so
  the pages stay the same and no contract changes. The normal build does not contain the demo.
- A player in the header replaces pause, resume and stop: play, pause, 1x to 60x (10x at first), and a slider for the time.
  Switching to another controller of the same scenario keeps the time, so the same moment can be compared.
- The demo opens on `grid` with `predictive`, never on placeholder data. A line says that these are recorded simulations.
- **Runs** lists the recordings instead of the form for new runs. Analytics and Forecasts show the whole recorded hour.
- **Beat the AI** cannot be played without SUMO. It shows one recorded round with the replay view of decision 0027:
  the careful rule against the AI, labelled as a rule and not a person, in a round picked like the seeds above.
- `python -m traffic_api.demo record` makes all recordings again; same seeds, same files.

### 3. Where it is
`https://k-harsha-vardhan18.github.io/traffic-ai/`, published by a GitHub Actions workflow after every merge into
`main`, only from files in the repository. The recordings (about 8 MB) are committed. The site stores nothing about visitors.
The maintainer switches it on once: repository Settings, Pages, Source "GitHub Actions".

## Considered and left out
- **A server running real simulations:** costs money, and strangers could start runs.
- **SUMO in the browser:** a large project of its own.
- **All six controllers on every scenario:** twice the size, and the report has their results.
- **A page with all results:** the report has them; step 30 links it from the README.

## Done when (checks)
1. Every recorded file is valid under its contract, and the delay recorded for each run equals `compare` with the same
   seed and controller; recordings are never made with test seeds.
2. The averages shown equal `docs/results/step-28/summary.json`.
3. Player: play, pause, speeds, slider forwards and backwards, end of the recording, switching controllers at the same time.
4. The built demo makes no call to `/v1`, and opens directly on every page's address under `/traffic-ai/`.
5. In the browser, from the built files with no API running: every page, also at phone width; the time to open is measured.
6. The normal dashboard and its tests are unchanged.
7. After the merge and the maintainer's switch: the public address works.

## As built
- `grid-jam` uses seed 2010. The three controllers were run on the ten tuning seeds for this; the averages equal step 27's.
  The game round is number 37, out of rounds 1-40, in which the rule won 22 (1,885 s against 1,913 s on average).
- "Typical" is about the *differences* between the controllers, not about the traffic: the `varied` hour (seed 2001) is far
  busier than most (211 s delay with `predictive`, average over the test seeds 80 s). The Runs page says so.
- The recorder is `traffic_api.demo`, not `traffic_simulation.demo`: it needs the forecasts, the predictive
  controller and the game together, and the simulation package must not depend on those.
- The play button and the slider are only on Overview and Network. Runs, Analytics and Forecasts show the whole hour, so
  there they would do nothing.
- A recording opens at minute 10, with traffic on the roads. It does not start by itself if the visitor's system asks for
  less motion.
- Size: 8.5 MB for all recordings; an hour of `grid-jam` is 0.7 MB plus 0.6 MB of forecasts. A visitor loads 0.7 MB
  before the first picture, which came after about 0.3 s from a local server on the development PC. Not measured on a real
  phone; the phone check was a phone-sized window.
- Cards now shrink on narrow screens (`Card` in `ui.tsx`), in the normal dashboard too: the Overview was wider than a phone.
