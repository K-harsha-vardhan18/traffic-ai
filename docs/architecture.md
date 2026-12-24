# Architecture

How the system works as built (plan steps 1-30). The reasons are in `docs/decisions/`; every endpoint, file and
message between modules is in `docs/interfaces.md`.

## Overview

```mermaid
flowchart LR
    subgraph run["One run, in memory"]
        direction TB
        sumo["SUMO<br/>traffic simulator"]
        sensors["Road sensors<br/>count, occupancy, speed"]
        forecast["Arrival forecast<br/>XGBoost, 15 to 60 s ahead"]
        controller["Signal controller<br/>predictive or a baseline"]
        sumo -->|"every second"| sensors
        sensors -->|"every 5 s"| forecast
        sensors -->|"every 5 s"| controller
        forecast --> controller
        controller -->|"length of the current green"| sumo
    end
    sumo -->|"exact state,<br/>for measuring only"| results["KPIs, live updates,<br/>run files"]
    results -->|"separate thread"| db[("PostgreSQL")]
    api["FastAPI"] -->|"start, pause, stop"| run
    results --> api
    db --> api
    api <-->|"HTTP and WebSocket"| ui["React dashboard"]
    results -->|"recorded runs"| demo["Online demo<br/>static files"]
```

## One decision, every 5 simulated seconds

```mermaid
sequenceDiagram
    participant S as SUMO
    participant D as Sensors
    participant F as Forecast
    participant C as Predictive controller
    S->>D: cars passing the two loops of each lane
    D->>C: queue estimate per lane
    D->>F: arrivals and signal colours so far
    F->>C: arrivals per lane in the next 60 s
    C->>C: try about 200 plans per junction in the queueing model
    C->>S: how long the current green lasts
    Note over S: SUMO's own program keeps yellow and all-red
```

- **Only sensor data.** Every incoming lane has two induction loops, one near its start and one at the stop line. Controllers and
  forecasts see only those, the signal state and fixed facts about the roads. Exact positions and queues are used only to
  measure results (decision 0014). One baseline, `actuated`, is SUMO's own program with SUMO's own detectors.
- **The controller cannot break safety rules.** It only chooses how long a green lasts, within 5 to 60 s. Yellow
  and all-red belong to the signal program, and commands outside the limits are rejected.
- **It never stops a run.** If a decision fails, the signals keep their program; without a forecast it assumes that
  the last minute's traffic goes on (decision 0023).

## Modules

| Part | Does | Main files |
| --- | --- | --- |
| `services/simulation` | Generates networks and random traffic, runs SUMO through TraCI, sensors, baseline controllers, KPIs, comparisons | `runner.py`, `backend.py`, `sensors.py`, `baselines.py`, `experiment.py` |
| `services/forecasting` | Features, training and live use of the arrival model | `features.py`, `live.py`, `models/arrivals-2/` |
| `services/optimization` | Queueing model and the predictive controller | `queueing.py`, `planner.py`, `controller.py` |
| `services/ingestion` | Checks run files against the contracts and stores them in PostgreSQL while a run goes on | `follow.py`, `repository.py` |
| `apps/api` | Starts and controls runs, live updates, reports, the game, the recorder of the demo | `main.py`, `games.py`, `demo.py` |
| `apps/frontend` | The dashboard, live or with recordings | `src/pages`, `src/live`, `src/demo` |
| `packages/contracts` | JSON Schemas for everything that crosses a module border, with examples | `schemas/`, `fixtures/` |
| `database` | Migrations | `migrations/` |
| `infrastructure` | Docker images and the Compose stack | `Dockerfile`, `compose.yaml` |

`simulation` depends on no other module. It finds the predictive controller through a Python entry point, so a new controller can
be added without changing it; every controller implements the same `Controller` interface (decision 0002).

## Rules that shape it

- **The control loop never waits for the database.** A run works in memory and writes files; another thread stores
  them in PostgreSQL. The dashboard's live updates come from memory too.
- **Same seed, same run.** A YAML file describes a scenario; with the seed it fixes network, traffic, vehicles and
  incidents. SUMO and all packages are pinned to exact versions.
- **Separate seeds.** Training 1001-1030, tuning 2001-2010, test 9001-9020, game 5001-5999. The test seeds were used once,
  for the results in `docs/results/step-28`; the predictive controller refuses them otherwise.
- **Contracts first.** Messages are checked against their schema, unknown fields are rejected, and every change has a
  version and a decision record.
- **One message format, live or recorded.** The WebSocket and `updates.jsonl` carry the same updates, so the online
  demo shows the same pages as a live run.

## Where it runs

- **On your computer:** `infrastructure/compose.yaml` starts PostgreSQL, the migrations and the API; the dashboard runs with
  Vite. Ports are open to this computer only. There is no login, and the database password is an example, so do not put
  the stack on the internet as it is.
- **Online demo:** static files on GitHub Pages, without API, database or SUMO (decision 0028).
- **Limits:** runs live in the API's process, by default one at a time. Restarting the API ends them.

Nothing here controls real traffic lights.
