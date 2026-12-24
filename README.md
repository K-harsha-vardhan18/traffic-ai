# Traffic Signal AI

Traffic lights that plan ahead. The controller reads road sensors, forecasts how many cars will arrive in the next
minute, and every five seconds chooses how long each green should last. It is built and tested in the traffic simulator
[SUMO](https://eclipse.dev/sumo/), against five other ways to run the same signals, with the same cars.

**[Try it in your browser](https://k-harsha-vardhan18.github.io/traffic-ai/)**, nothing to install ·
[Watch the video](https://k-harsha-vardhan18.github.io/traffic-ai/demo.mp4) (54 s, no sound) · [Full results](docs/results/step-28/report.md)

![The same rush-hour moment on 12 junctions, first run by the AI, then with fixed signal times](docs/media/demo.gif)

*One moment of one recorded run, first with the AI, then with fixed signal times. The averages are below.*

## Results

Average delay per car in seconds, over 20 random traffic patterns that were kept aside for this test. Lower is better.

| Controller | Grid, 12 signals | Corridor, 3 signals | Overloaded grid, 12 signals |
| --- | ---: | ---: | ---: |
| **AI (`predictive`)** | **72.4** | 79.9 | 227.1 |
| `actuated` (SUMO's own, extends greens while cars arrive) | 82.7 | **78.9** | 259.9 |
| `reactive` (green for the longer queue) | 86.7 | 93.5 | 231.7 |
| `webster` (fixed plan, calculated for the average traffic) | 100.8 | 129.0 | **216.1** |
| `fixed_time` (equal fixed times) | 101.8 | 129.2 | 295.8 |
| `max_pressure` | 134.6 | 97.5 | 636.6 |

- **Grid:** the AI is best, ahead of every other controller on all 20 patterns.
- **Corridor:** no clear difference between the AI and `actuated`. Both are clearly ahead of the rest.
- **Overloaded grid:** the AI loses to `webster` by 11 s. Its leads over `reactive` and `actuated` are not certain.

The picture is similar with a second driving model (IDM instead of Krauss). The
[report](docs/results/step-28/report.md) has the uncertainties, both driving models and all other measures; the AI's
settings were chosen on different traffic than this test.

## What it looks like

| | |
| --- | --- |
| ![Map of 12 junctions, coloured by queue length](docs/media/network.png) **Network:** queues and signals, live or recorded | ![Predicted and real arrivals per approach](docs/media/forecasts.png) **Forecasts:** predicted and real arrivals |
| ![Recorded runs next to the averages](docs/media/runs.png) **Runs** in the online demo | ![Two views of one junction from above](docs/media/play.png) **Beat the AI:** the same junction, two ways to run it |

## How it works

1. Two sensors in each lane count cars. The controller sees only what real sensors could: never exact positions.
2. A model (XGBoost) forecasts the arrivals on every lane for the next 15 to 60 seconds, with a range.
3. A queueing model works out what about 200 signal plans per junction would lead to, and the best one is used.
4. The controller only sets how long a green lasts, between 5 and 60 seconds. Yellow and all-red stay automatic.

Everything around it is in this repository too: random traffic and networks from code, live control over an API (FastAPI),
storage in PostgreSQL, and a dashboard (React). [docs/architecture.md](docs/architecture.md) has diagrams of the whole system.

## Run it yourself

You need [Git](https://git-scm.com/) and [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Compose v2). SUMO
1.28.0 and every Python package are inside the images, in exact versions. The commands work in PowerShell and in
Linux and macOS shells. The first build downloads about 700 MB, which takes several minutes, or longer on a slow
connection. The images need about 2.5 GB of disk space.

```shell
git clone https://github.com/K-harsha-vardhan18/traffic-ai.git
cd traffic-ai
cp .env.example .env
docker compose --env-file .env -f infrastructure/compose.yaml up -d --build --wait
```

This starts PostgreSQL and the API (http://127.0.0.1:8000/docs). Both can only be reached from your own computer.

### Reproduce a benchmark
Three controllers on the same hour of traffic on the corridor, simulated from scratch. This took 6 minutes on a laptop; the
results appear when the runs are done:

```shell
docker compose --env-file .env -f infrastructure/compose.yaml run --rm --no-deps --entrypoint python simulate -m traffic_simulation.compare --scenario varied --seeds 2001 --controllers predictive actuated fixed_time --workers 3 --output /runs/benchmark
```

Expected average delays: `predictive` **210.7 s**, `actuated` **225.2 s**, `fixed_time` **261.1 s**. These are the numbers the online
demo shows for this hour, a busier one than most. The same seed always gives the same cars. To run it again, choose another
name instead of `benchmark`. In Git Bash on Windows, write `//runs/benchmark` with two slashes.

With `--scenario grid --seeds 2008` (12 signals, about 10 minutes) the expected values are 73.1, 83.4 and 101.9 s.

The test patterns behind the results table (seeds 9001-9020) are used up, so this command refuses them.

### Use the dashboard
Needs [Node.js](https://nodejs.org/) 22.12 or newer. With the stack from above running (in PowerShell, write `npm.cmd` if
`npm` is blocked):

```shell
npm ci
npm run dev:frontend
```

Open http://127.0.0.1:5173/runs, choose a scenario and a controller, and press **Start and watch**. The header pauses, resumes and
stops the run. **Analytics** shows queues, traffic and delay per junction, **Forecasts** what the model expected and what came.

### Beat the AI
Open http://127.0.0.1:5173/play: you run one junction for three minutes and decide only when a green ends (button or
space bar), while the AI runs the same junction with the same cars. The lower total delay wins, and afterwards both sides are
replayed next to each other. A round number (1-999) always gives the same cars. It is a game, not an evaluation: one round
can be luck, and over 40 rounds the AI was level with a simple rule that never looks away.

### Stop
```shell
docker compose --env-file .env -f infrastructure/compose.yaml down
```

This keeps the data. With `-v` at the end, it also deletes this project's database and runs.

## Known limitations

- **Simulation only.** Traffic is random within ranges we assumed, not measured on real roads. Nothing here is certified for, or
  connected to, real signals.
- **Perfect sensors.** No sensor misses a car, breaks or reports late. The results hold only for that.
- **It does not always win**, see the results above. When far more cars come than fit, no controller here keeps waits short: on
  the overloaded grid, 18% of cars wait over five minutes with the AI.
- **Simple roads.** Regular grids of 3 and 12 signals, with cars, trucks and buses. No pedestrians, cyclists, trams or priority for
  buses.
- **Broken-down cars** between two junctions are handled hardly better than by the other controllers.
- **Forecasts fit the traffic they learned from.** With cars only and heavy traffic (scenarios `medium` and `high`) they
  expect too few cars.
- **For one computer.** The API has no login and runs one simulation at a time; restarting it ends the run.

## For developers

| Read | For |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | How the parts work together |
| [docs/interfaces.md](docs/interfaces.md) | Every endpoint, file and message |
| [docs/decisions](docs/decisions) | Why things are the way they are, in 28 records |
| [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md) | The plan, with a "done when" for every step |
| [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md) | Working rules, all commands, detailed status |

### Tests
The full Python test suite, with real SUMO and PostgreSQL, as in CI (about half an hour):

```shell
docker compose --env-file .env -f infrastructure/compose.yaml --profile test run --rm --build test
```

The contract tests and the dashboard, after `npm ci`:

```shell
npm run test:contracts
npm run check:frontend
npm run build:frontend
npm run build:demo
```

### Without Docker
Needs Python 3.12 and SUMO 1.28.0 on PATH. PowerShell, in the repository's folder (on Linux and macOS, `.venv/bin/python`):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -c constraints.txt -e ".[dev]" -e services/simulation -e "services/ingestion[test]" -e "services/forecasting[model]" -e services/optimization -e apps/api
.venv\Scripts\python.exe -m traffic_simulation --scenario varied --controller predictive --output artifacts/my-run
.venv\Scripts\python.exe -m pytest services/optimization/tests
```

Tests that need PostgreSQL skip unless `TEST_DATABASE_URL` is set.

### Control a run over HTTP
Runs play at 10x real time (`TRAFFIC_SIM_SPEED` in `.env`; 0 = as fast as possible). In PowerShell, with the stack running:

```powershell
$api = "http://127.0.0.1:8000"; $run = [guid]::NewGuid().ToString()
Invoke-RestMethod -Method Post "$api/v1/runs" -ContentType "application/json" -Body (@{
    schema_version = "1.2.0"; run_id = $run; scenario_id = "varied"; controller_type = "predictive"; seed = 42
    duration_s = 300; step_length_s = 1; status = "created" } | ConvertTo-Json)
function Send-RunCommand($action) {
    Invoke-RestMethod -Method Post "$api/v1/runs/$run/commands" -ContentType "application/json" -Body (@{
        schema_version = "1.1.0"; run_id = $run; command_id = [guid]::NewGuid().ToString()
        action = $action } | ConvertTo-Json)
}
Send-RunCommand start    # then: pause, resume, stop
Invoke-RestMethod "$api/v1/runs/$run"
Invoke-RestMethod "$api/v1/runs/$run/kpis"   # queues, traffic and delay per window
```

### Contributing changes
Work happens on feature branches that are merged into `main`; CI runs on every push and pull request. Every merge into `main`
publishes the online demo again.

## License

No license is granted: all rights reserved. You may read the code here and run it to try it out, but not reuse, change or
redistribute it without permission. SUMO and the packages it uses have their own licenses.
