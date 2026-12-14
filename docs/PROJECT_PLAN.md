# Traffic Signal AI — Project Plan

Predictive traffic-signal control: SUMO simulation -> PostgreSQL -> FastAPI + React dashboard -> XGBoost arrival forecasting -> queueing model + optimizer -> controller comparison.

Progress: Phases 1-2 believed complete (steps 1-8) — **verify against each "Done when" before building on them.**

## Phase 1 — Foundation and traffic simulation
Goal: Run a small road network in SUMO and extract real simulation measurements.

1. **Initialize the repository** — monorepo with backend/, frontend/, simulation/, ml/, tests/ and Docker config. *Done when:* clean repo with README and working Python/Node environments.
2. **Create a 3-intersection SUMO network** — three connected traffic signals, roads, routes, vehicle demand. *Done when:* SUMO opens and vehicles travel through all three intersections.
3. **Build a simulation runner** — Python service that starts, advances, pauses, stops SUMO via TraCI. *Done when:* a simulation runs from a Python command with no manual interaction.
4. **Extract traffic measurements** — per-lane vehicle counts, queue lengths, waiting times, signal phases. *Done when:* a timestamped dataset is generated from one run.

## Phase 2 — Production-style data infrastructure
Goal: Make traffic observations persistent, queryable and reproducible.

5. **Design the PostgreSQL schema** — intersections, lanes, simulation runs, observations, forecasts, signal decisions. *Done when:* migrations create the DB from scratch.
6. **Build the ingestion pipeline** — validate and batch-write measurements into PostgreSQL. *Done when:* observations appear in PostgreSQL during a simulation.
7. **Create historical queries** — by simulation, intersection, lane, time range. *Done when:* the last 5 minutes of measurements can be retrieved.
8. **Containerize the services** — Docker Compose for PostgreSQL and backend; SUMO integration documented. *Done when:* a new developer can launch the services reproducibly.

## Phase 3 — Backend and frontend
Goal: A working traffic control center visible in the browser.

9. **FastAPI simulation endpoints** — start, pause, resume, stop. *Done when:* commands work over HTTP.
10. **React dashboard shell** — React, TypeScript, Tailwind, navigation. *Done when:* browser shows the dashboard with placeholder data.
11. **Visualize the road network** — intersections and roads via React Flow or SVG. *Done when:* all three intersections appear with their connections.
12. **Stream live simulation updates** — WebSockets send queue lengths and signal states. *Done when:* dashboard values update while SUMO runs.
13. **Add simulation controls** — scenario selection, controller selection, start/pause. *Done when:* a user can start and observe a simulation from the browser.

**Milestone 1: Visual working demo.**

## Phase 4 — Traffic analytics and spillback detection
Goal: Understand what is happening across the road network.

14. **Calculate traffic KPIs** — arrival rate, departure rate, mean delay, queue length, throughput. *Done when:* KPIs agree with independently checked sample data.
15. **Build traffic charts** — queue lengths, arrival rates, waiting-time trends. *Done when:* selecting an intersection updates its charts.
16. **Add congestion indicators** — green/yellow/red from defined queue thresholds. *Done when:* a congested intersection is visibly highlighted.
16a. **Random, time-varying scenarios** — a seeded scenario generator that extends the YAML scenario format with a demand-profile section. Each seed draws: per-entry base demand levels; a random peak (timing and size); random short surges; random incidents (a lane blocked for a time at a random place). Optionally driver variety (SUMO `speedFactor`, `sigma`, a vehicle mix including trucks). A fixed train/tuning seed list and a held-out test seed list, defined in one place: nothing is tuned or trained on test seeds. `low`/`medium`/`high` stay as fixed regression/demo scenarios. Same seed + config => identical results; every run records its seed. Needs a decision record (0012) proposing the profile format and value ranges, approved before it is built. *Done when:* the generator produces reproducible, varied scenarios from a seed, demand rates visibly vary over time in a run (checked in a test against the generated route file), and the train/test seed split is defined in one place.
    *Why:* with constant Poisson demand there is nothing to forecast, so ML (steps 18-20) and predictive control could not beat a moving average or reactive control. Must land before step 18.
17. **Track spillback conditions** — measure downstream road storage, detect queues approaching the upstream junction. *Done when:* spillback events are recorded with road and timestamp.
17a. **Sensor-only data for controllers and ML** — controllers and forecasts may use only what real intersections measure; exact SUMO state (ground truth) is kept for evaluation. *Done when:* every incoming lane has generated detectors; detector counts agree with SUMO's own detector output; a test proves controllers cannot reach ground-truth lane values; and the queue-estimate error against true queues is reported for `varied` runs. Must land before step 18, after 16a.
    *Why:* today `Snapshot.lanes` (`traffic_simulation/controllers.py`) hands controllers exact lane values that no real intersection has. Changing this after steps 18-25 would mean rebuilding the features, the model and the controllers.
    1. **Decision record first** (0014, or the next free number), approved before building: detector positions, reporting interval, the observation fields and units, and the `Snapshot` change (amends decision 0002). If detector data leaves the simulation process (database, API, live stream, recorded files read by another module), it also needs a new shared contract, e.g. `DetectorObservation` 1.0.0, under the AGENTS.md contract rules.
    2. **Detectors from code:** the network generator places SUMO E1 induction loops on every incoming lane: one at the stop line and one advance loop upstream (starting proposal: 100 m before the stop line, or mid-lane on short lanes). Optional E2 lane-area detectors stand in for cameras and are reported separately. Existing networks and fixed-scenario results must not change.
    3. **Sensor observations:** per detector and interval: vehicle count, occupancy (%), mean speed (null when no vehicle passed).
    4. **Controller interface:** replace `Snapshot.lanes` with sensor observations. Allowed inputs: detector data, signal state and timing, static network facts, simulation time. Not allowed: exact queues, vehicle ids, positions, waiting times, the scenario's drawn demand profile, or its seed.
    5. **Queue estimation:** estimate each lane's queue from advance-loop counts in minus stop-line counts out, corrected for drift (e.g. reset when the stop line is clear on green). Queues reaching past the advance loop cannot be counted directly; document how that case is handled. Report mean absolute error and bias against true queues, separately for congested periods.
    6. **Evaluation stays on ground truth:** KPIs (step 14), congestion colours (16) and spillback events (17) are unchanged. Anything shown from estimates is labelled "estimated".
    7. **Optional sensor faults**, off by default and drawn from the run's seed: missed detections (2-5%), dead detectors, reporting delay. Needed at the latest for step 28.
    Consequences for later steps: step 18 features and the forecast inputs come from detectors only, with target arrivals measured at the advance loop; reactive and Max-Pressure controllers (22) use estimated queues. A ground-truth controller may be run only as a labelled "perfect information" upper bound.

## Phase 5 — Machine learning
Goal: Predict future arrivals rather than reacting only to current traffic.

18. **Create forecasting features** — lagged arrivals, recent queue growth, signal phase, time features. *Done when:* a reproducible training dataset exists without future leakage.
19. **Train an XGBoost arrival model** — predict arrivals for the next control horizon with time-based train/validation. *Done when:* predictions and MAE are saved for unseen scenarios.
20. **Serve live forecasts** — load the model and forecast during simulation. *Done when:* dashboard shows predicted vs actual arrivals.

## Phase 6 — Queueing theory and optimization
Goal: Turn forecasts into mathematically justified signal-timing decisions.

21. **Implement the queueing model** — arrivals, departures, signal capacity, finite road storage. *Done when:* queue predictions pass conservation and boundary-condition tests.
22. **Build fixed-time and reactive baselines** — fixed-duration signals; controller using current queues. *Done when:* both run on the same SUMO scenarios.
23. **Build a predictive optimizer** — forecast arrivals + queue estimates -> feasible green-time allocations. *Done when:* optimizer produces valid timings within constraints.
24. **Coordinate neighbouring signals** — upstream departures, travel delays, downstream storage. *Done when:* controller avoids releasing excess traffic into blocked roads.
25. **Integrate predictive control** — forecasting + queueing + optimization + TraCI in a repeated loop. *Done when:* the full controller runs without manual intervention.

## Phase 7 — Scale the road network
Goal: Show the architecture supports more than a tiny simulation.

26. **Expand to 10+ intersections** — larger configurable network with turning movements and travel times. *Done when:* same controller runs on at least 10 connected signals.
27. **Test network-wide coordination** — does congestion propagate, how does the controller respond. *Done when:* controller evaluated under at least one spillback scenario.

## Phase 8 — Evaluation and GitHub release
Goal: Prove performance and make it easy for anyone to explore.

28. **Build experiment comparison** — fixed-time, reactive, predictive under matched demand and seeds. *Done when:* comparison tables and charts generate automatically.
29. **Add a browser demo mode** — load recorded results without a live SUMO backend. *Done when:* a visitor can explore the dashboard without installing anything.
30. **Finalize GitHub release** — automated tests, setup instructions, architecture diagram, screenshots, demo video. *Done when:* a fresh checkout reproduces a benchmark and the README links to a working demo.

---

## Review recommendations (from planning review, Dec 2026)

### Highest priority
1. **Stronger baselines.** Add Max-Pressure, SUMO's built-in actuated controller, and a Webster-optimized fixed-time plan in addition to the plain fixed-time and reactive baselines (step 22). Beating weak baselines is not a credible result.
2. **Forecast must have lead time.** Measure arrivals at upstream detectors/lanes; forecast horizon must exceed travel time to the stop line. Use time-varying demand (peaks, surges, incidents) so the forecast has something to learn. Always report naive baselines (persistence, moving average) next to XGBoost MAE. Split train/test **by scenario and seed**, not only by time.
3. **Define a `Controller` interface and a YAML scenario config early** (network, demand, seed, duration, controller). Steps 13, 22 and 28 all depend on them; adding them at Phase 6 means refactoring Phases 3-5.
4. **Generate networks from code** (`netgenerate` or a Python grid generator, configurable size) so step 2 (3 intersections) and step 26 (10+) are the same generator with different parameters.

### Engineering practices
- **Track SUMO teleports and collisions** as KPIs and flag them in comparisons; teleports hide gridlock.
- **Keep PostgreSQL out of the control loop.** Controller reads live in-memory state; persistence is asynchronous. Use batched COPY, partition by run, or consider TimescaleDB for volume.
- **Demo mode (step 29) uses the same message schema as the live WebSocket stream**, so the frontend has one code path (live or replay). Recorded runs as static JSON/Parquet on GitHub Pages.
- **CI from Phase 1**, not step 30: GitHub Actions with a pinned SUMO Docker image; add tests incrementally.
- **Multiple seeds** per benchmark; report mean +/- confidence interval. Metrics: mean delay, travel time, stops, max queue, throughput, spillback count, teleports.
- **Optimizer (step 23):** rolling-horizon formulation with min/max green, yellow/all-red clearance, cycle limit; solve with scipy/cvxpy/OR-Tools. Validate phase transitions before sending to TraCI.
- **Define the control interval** (e.g. every 5 s sim time) and a latency budget for forecast + optimize + TraCI.
- **Define spillback precisely** (step 17), e.g. queue occupancy above X% of link storage for more than N seconds.
- **Handle SUMO crashes** mid-run (run status in DB, clean restart).
- Consider extra scenarios: incident/lane closure, demand surge.
- README: pin SUMO version, license, known limitations (including cases where predictive control does not win).
