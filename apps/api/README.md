# API

Owner: API. FastAPI service: health plus simulation run control (plan step 9, decision 0006).

Install from the repository root together with the local packages it uses:

```powershell
.venv/Scripts/python -m pip install -c constraints.txt -e services/simulation -e services/ingestion -e "services/forecasting[model]" -e apps/api
```

| Endpoint | Behaviour |
| --- | --- |
| `GET /healthz` | Process liveness only (no database check) |
| `GET /v1/scenarios` | ScenarioCatalog 1.0.0: registered scenarios and controllers (no database needed) |
| `GET /v1/runs` | Recent runs, newest first (`status`, `limit` 1–200), plus `live_run_ids` this process controls |
| `POST /v1/runs` | Register a SimulationRun 1.2.0 (status `created`, `controller_type` a registered controller); 201 new, 200 identical repeat |
| `GET /v1/runs/{run_id}` | The stored SimulationRun |
| `POST /v1/runs/{run_id}/commands` | SimulationCommand 1.1.0: `start`, `pause`, `resume`, `stop`; 202 with the run after it |
| `GET /v1/runs/{run_id}/kpis` | TrafficKpis 1.0.0: live from memory, else the run's `kpis.json`; 409 if there are none (decision 0010) |
| `GET /v1/runs/{run_id}/forecasts` | ForecastReport 1.0.0: predicted and real arrivals, live from memory, else the run's `forecast_report.json`; `horizon_s` (15, 30, 45 or 60) returns one horizon, another value is a 422; 409 with the reason if the run has no forecasts (decision 0018) |
| `WS /v1/runs/{run_id}/live` | SimulationUpdate 1.0.0 pushed while the run is live in this process: latest snapshot on connect, at most 10 per second (latest wins), final update then close 1000; 4404 unknown run, 4409 not live (decision 0007) |
| `POST /v1/games` | "Beat the AI" (decision 0027): prepare a GameRound 1.0.0; needs no database; counts as an active run |
| `POST /v1/games/{game_id}/commands` | GameCommand 1.0.0: `end_green`, `abandon` |
| `GET /v1/games/{game_id}`, `/replay` | The round with its result; both sides second by second, only once it is completed |
| `WS /v1/games/{game_id}/live` | GameUpdate 1.0.0, the player's side; the round starts when the browser connects |

Errors: 404 unknown run, 409 invalid state or reused `command_id`, 422 invalid payload,
503 database not configured or unreachable. Interactive docs: `/docs`.

Settings (environment):

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | none | PostgreSQL with migrations applied; run endpoints return 503 without it |
| `TRAFFIC_RUNS_DIR` | `artifacts/api-runs` (`/runs` in Docker) | Run directories (`<run_id>/metadata.json`, `observations.jsonl`, `summary.json`) |
| `TRAFFIC_SIM_SPEED` | `10` | Simulated seconds per wall-clock second; `0` = as fast as possible |
| `TRAFFIC_MAX_ACTIVE_RUNS` | `1` | Concurrent SUMO runs, a round of the game included; one more start is a 409 |

The API owns the runs it starts: each gets a step-loop thread (SUMO is its own process)
and a live-ingestion thread, so database writes stay off the step loop. Pause, resume
and stop only work for runs started by the same API process.

Every run forecasts its arrivals in the step loop (about 10 ms per 5 simulated seconds) and writes them to
`forecasts.jsonl`; the ingestion thread stores them in PostgreSQL. `metadata.json` says under `forecasts`
which model was used, or why the run has no forecasts. A failure in forecasting never stops a run.

A round of the game lives in memory (`games.py`): no database, and its files are deleted when it ends. Only the
latest round can be read or replayed.

`python -m traffic_api.demo record` simulates and records everything the browser demo shows (decision 0028), into
`apps/frontend/demo`. It lives here because it needs the controllers, the forecasts and the game together. It refuses
every seed that is not a tuning seed. `pick` and `pick-round` show how the seeds and the round were chosen.

Tests: `apps/api/tests` (fake backend; needs `TEST_DATABASE_URL`, except `test_games_api.py`),
`tests/test_api_simulation.py` and `tests/test_api_game.py` (real SUMO over HTTP).
