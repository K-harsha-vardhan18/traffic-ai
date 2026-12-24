# Traffic Signal AI — Project Plan

Predictive traffic-signal control: SUMO simulation -> PostgreSQL -> FastAPI + React dashboard -> XGBoost arrival forecasting -> queueing model + optimizer -> controller comparison.

Progress: Phases 1-2 believed complete (steps 1-8) — **verify against each "Done when" before building on them.**

## Changes the maintainer decides on (explain first, then implement or skip)

These changes address known limitations. They are **not** approved work. Each one is a checkpoint: the agent explains it, the maintainer answers "implement" or "skip", and only then does work on it start.

**Instructions for the agent.** When you reach the step in the "Decide at" column, before building that step:
1. Read the change below and check it against the current code; say so if it is out of date.
2. Explain it to the maintainer in plain language, in under a page: what it is, with a small example from this project; what is wrong without it; exactly what would change (files, contracts, results); rough size and added run time; what is lost by skipping it, now and later; and your recommendation with the reason.
3. Ask "implement or skip?" and stop. Silence, or a general "do step N", is not an answer to this question.
4. Record the answer and its date in the Status column. If skipped, add the limitation to the list for the README (step 30) and continue with the step without it. If implemented, give it tests and meet its "Done when". Contract changes still need their own decision record and approval.
5. Ask about one change at a time, and do not ask again about a decided change unless something relevant has changed.

| # | Change | Decide at | Status |
| --- | --- | --- | --- |
| 1 | Random, time-varying demand | 16a | implemented (decision 0012) |
| 2 | Sensor-only data for controllers and ML | before 17a | **implement** (2026-12-14), with the advance sensor near the start of the lane; done (decision 0014) |
| 3 | Many seeds and a held-out test set | before 18 | **implement** (2026-12-14): the split exists (`traffic_simulation/seeds.py`); collecting data and building the dataset refuse test seeds (step 18, decision 0016); training accepts only training seeds, saved models list them, and the test seeds have their own command, to be run once in step 28 (step 19, decision 0017) |
| 4 | Check the queueing model against SUMO | before 21 | **implement** (2026-12-15); done with step 21 (decision 0019) |
| 5 | Forecast uncertainty | before 19, used in 23 | **implement** (2026-12-14): the model gives a low and a high value (step 19, decision 0017); compared in step 23 (decision 0021): no clear difference |
| 6 | Fairness limit on waiting | before 23 | **implement** (2026-12-16), adapted: the 120 s limit on red in the optimizer, long waits count extra, and fairness figures for every controller; done with step 23 (decision 0021) |
| 7 | Sensor faults | after 17a, at the latest before 28 | **skip** (2026-12-21): results hold for perfectly working detectors; listed under known limitations below |
| 8 | Strong baselines (Webster, actuated, Max-Pressure) | before 22 | **implement** (2026-12-15); done with step 22 (decision 0020) |
| 9 | Turn lanes and turn phases | before 21, built by 26 | **implement** (2026-12-15): the queueing model handles any number of lanes and green phases (step 21); the generator options `turn_lanes` and `turn_share` and the `grid` scenario are built in step 26 (decision 0024) |
| 10 | Driver and vehicle variety | before 18 | **implement** (2026-12-14); done (decision 0015) |
| 11 | Second driving model (Krauss vs IDM) | before 28 | **implement** (2026-12-21): built with step 28; a prototype on `varied` (5 tuning seeds, nothing retuned) ran cleanly under IDM with nearly the same ranking; in the final run the order stayed the same on `grid` and `grid-jam`, and on `varied` two pairs that are level swapped (decision 0026) |

**Change 2 — Sensor-only data.** Controllers and ML see only what real detectors measure (counts, occupancy, speed), not SUMO's exact queues. The full work description and "Done when" are in step 17a. *If skipped:* steps 18-25 use exact simulator state, results must be described as "with perfect information", the sensor-only rule in `CLAUDE.md` must be removed, and change 7 is dropped.

**Change 3 — Many seeds and a held-out test set.** The split exists: train 1001-1030, tuning 2001-2010, test 9001-9020. What remains is enforcing it: training and tuning code refuses test seeds, every saved model and result records the seeds it used, and final comparisons run every controller on the same test seeds and report mean and 95% confidence interval. *Done when:* a test shows that training or tuning on a test seed fails, and saved models and results list their seeds. *If skipped:* the split relies on discipline alone, and a mistake could make results look better than they are.

**Change 4 — Check the queueing model against SUMO.** Step 21 only requires conservation and boundary tests, which a model can pass while still predicting wrong queues. Replay SUMO's recorded arrivals and signal timings through the model and compare predicted with true queues; measure saturation flow, lost time and travel time from our own runs instead of assuming them. *Done when:* mean absolute error and bias per lane are reported for several look-ahead times, separately for congested periods, on seeds not used to fit the parameters. *If skipped:* when the optimizer makes poor decisions, there is no way to tell whether its model of the road is at fault.

**Change 5 — Forecast uncertainty.** Instead of one number ("8 cars will arrive"), the forecast gives a range (for example low 5, likely 8, high 13, using XGBoost quantile regression), and the optimizer chooses timings that hold up across that range. *Done when:* the share of actual arrivals inside the range is reported on unseen seeds next to the intended share, and the optimizer is compared with and without the range. *If skipped:* the optimizer treats every forecast as exact, so a bad forecast leads to a confidently bad decision. It can be added later, at the cost of retraining the model.

**Change 6 — Fairness limit on waiting.** Minimizing total delay can leave a quiet side road on red for a long time because few cars wait there. Add a limit on how long an approach with waiting vehicles can stay red (starting proposal: 120 s), and define what happens when not every limit can be met. *Done when:* a test with one busy and one quiet road shows the limit is respected, and comparisons report the longest wait per approach for every controller. *If skipped:* average delay may look slightly better, but some drivers may wait very long; still report the longest wait so this stays visible.

**Change 7 — Sensor faults.** Real detectors miss cars, break and report late. Add optional faults, off by default and drawn from the run's seed: 2-5% missed detections, dead detectors, and a reporting delay. *Done when:* the same seed gives the same faults, results with faults off are unchanged, and controllers are compared with and without faults. *If skipped:* results only hold for perfectly working detectors.

**Change 8 — Strong baselines.** Step 22 builds only plain fixed-time and reactive controllers. Add three stronger opponents: fixed-time with Webster-optimized timings, SUMO's built-in actuated control, and Max-Pressure. *Done when:* all of them run on the same scenarios and seeds as the predictive controller, tuned only on tuning seeds, and appear in every comparison. *If skipped:* beating weak opponents proves little, and a reviewer will ask about these three. The baselines rule in `CLAUDE.md` requires them today, so skipping also means changing that rule. Recommended: implement.

**Change 9 — Turn lanes and turn phases.** Step 26 already expands to 10+ intersections, and vehicles already turn. Today, though, each road has one lane per direction, so a car waiting to turn left blocks everyone behind it. Add dedicated turn lanes and protected turn phases to the network generator as an option. *Done when:* a generated network with turn lanes runs with every controller, and the existing networks are unchanged. *If skipped:* step 26 still happens, but results only apply to single-lane roads with simple signals. The controllers and the queueing model must handle more than two green phases, so deciding before step 21 avoids rework.

**Change 10 — Driver and vehicle variety.** All vehicles share one car type (5 m long, driver imperfection `sigma` 0.5). Add a mix of vehicle types: trucks and buses, cautious and aggressive drivers, different speeds and gaps, drawn from the run's seed. *Done when:* the same seed gives the same mix, the mix is set in the scenario file, and fixed-scenario results are unchanged. *If skipped:* results assume cars only. Longer vehicles change road capacity and the 7.5 m per queued car used by the congestion and spillback thresholds, so adding this after training means new training data and retraining.

**Change 11 — Second driving model.** SUMO moves cars with a car-following model (Krauss by default). Repeat the final comparison with a different one (IDM) to see whether the ranking of controllers stays the same. *Done when:* the step 28 report shows the ranking under both models on the same test seeds, including any change in order. *If skipped:* the winner might depend on one model's quirks. Cheap to add late; it only roughly doubles the run time of the final comparison.

**Known limitations for the README (step 30)**, from skipped changes:
- Change 7 skipped (2026-12-21): every detector works perfectly (no missed cars, dead detectors or late reports), so the results hold only for perfectly working detectors. Note for a later study: `actuated` reads SUMO's own detectors, so faults in our sensors would not reach it.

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
17a. **Sensor-only data for controllers and ML** (change 2: explain it and ask the maintainer "implement or skip?" first) — controllers and forecasts may use only what real intersections measure; exact SUMO state (ground truth) is kept for evaluation. *Done when:* every incoming lane has generated detectors; detector counts agree with SUMO's own detector output; a test proves controllers cannot reach ground-truth lane values; and the queue-estimate error against true queues is reported for `varied` runs. Must land before step 18, after 16a.
    *Why:* today `Snapshot.lanes` (`traffic_simulation/controllers.py`) hands controllers exact lane values that no real intersection has. Changing this after steps 18-25 would mean rebuilding the features, the model and the controllers.
    1. **Decision record first** (0014, or the next free number), approved before building: detector positions, reporting interval, the observation fields and units, and the `Snapshot` change (amends decision 0002). If detector data leaves the simulation process (database, API, live stream, recorded files read by another module), it also needs a new shared contract, e.g. `DetectorObservation` 1.0.0, under the AGENTS.md contract rules.
    2. **Detectors from code:** the network generator places SUMO E1 induction loops on every incoming lane: one at the stop line and one advance loop upstream (decided in 0014 and 0015: 15 m after the start of the lane, not 100 m before the stop line, because long queues reach past that). Optional E2 lane-area detectors stand in for cameras and are reported separately. Existing networks and fixed-scenario results must not change.
    3. **Sensor observations:** per detector and interval: vehicle count, occupancy (%), mean speed (null when no vehicle passed).
    4. **Controller interface:** replace `Snapshot.lanes` with sensor observations. Allowed inputs: detector data, signal state and timing, static network facts, simulation time. Not allowed: exact queues, vehicle ids, positions, waiting times, the scenario's drawn demand profile, or its seed.
    5. **Queue estimation:** estimate each lane's queue from advance-loop counts in minus stop-line counts out, corrected for drift (e.g. reset when the stop line is clear on green). Queues reaching past the advance loop cannot be counted directly; document how that case is handled. Report mean absolute error and bias against true queues, separately for congested periods.
    6. **Evaluation stays on ground truth:** KPIs (step 14), congestion colours (16) and spillback events (17) are unchanged. Anything shown from estimates is labelled "estimated".
    7. **Optional sensor faults**, off by default and drawn from the run's seed: missed detections (2-5%), dead detectors, reporting delay. Needed at the latest for step 28.
    Consequences for later steps: step 18 features and the forecast inputs come from detectors only, with target arrivals measured at the advance loop; reactive and Max-Pressure controllers (22) use estimated queues. A ground-truth controller may be run only as a labelled "perfect information" upper bound.

## Phase 5 — Machine learning
Goal: Predict future arrivals rather than reacting only to current traffic.

18. **Create forecasting features** — lagged arrivals, recent queue growth, signal phase, time features (decision 0016 leaves out the time since the start of the run: it would teach the model our generator, where the peak is always mid-run). *Done when:* a reproducible training dataset exists without future leakage.
19. **Train an XGBoost arrival model** — predict arrivals for the next control horizon with time-based train/validation. *Done when:* predictions and MAE are saved for unseen scenarios.
20. **Serve live forecasts** — load the model and forecast during simulation (decision 0018). *Done when:* dashboard shows predicted vs actual arrivals.

## Phase 6 — Queueing theory and optimization
Goal: Turn forecasts into mathematically justified signal-timing decisions.

21. **Implement the queueing model** — arrivals, departures, signal capacity, finite road storage. *Done when:* queue predictions pass conservation and boundary-condition tests.
22. **Build fixed-time and reactive baselines** — fixed-duration signals; controller using current queues. *Done when:* both run on the same SUMO scenarios.
23. **Build a predictive optimizer** — forecast arrivals + queue estimates -> feasible green-time allocations. *Done when:* optimizer produces valid timings within constraints.
24. **Coordinate neighbouring signals** — upstream departures, travel delays, downstream storage. *Done when:* controller avoids releasing excess traffic into blocked roads.
25. **Integrate predictive control** — forecasting + queueing + optimization + TraCI in a repeated loop. *Done when:* the full controller runs without manual intervention.
25a. **"Beat the AI" game (optional)** — requested 2026-12-15; the maintainer decided on 2026-12-20 to build it after step 28 and before step 29. The player controls the signals of one junction in the browser and the predictive controller plays the same scenario and seed; the lower total delay wins. The player only chooses when a green ends, within the minimum and maximum green; yellow and all-red stay automatic. The junction is shown as a 2D animation from above: cars moving along the roads, queues growing, signals changing (no 3D). Live updates contain only car counts per lane, so car positions are either approximated from them and labelled as such, or added through a contract change; decide in the design. Needs a contract for signal commands from the browser (decision record and approval first) and a slower playing speed. Game scores stay separate from the evaluation results (step 28), and test seeds are never used. Decide in the design whether it also works in the online demo (step 29), which runs without SUMO. *Done when:* a player can finish a round in the browser, watch the traffic in the 2D animation and see both total delays for identical traffic. (Decision 0027, approved 2026-12-24: one junction, one kind of traffic, the complete AI with its forecast model, real car positions through three new contracts, a tally kept in the browser; the online demo can only replay a recorded round.)

## Phase 7 — Scale the road network
Goal: Show the architecture supports more than a tiny simulation.

26. **Expand to 10+ intersections** — larger configurable network with turning movements and travel times. *Done when:* same controller runs on at least 10 connected signals. (Decision 0024: the `grid` scenario, 12 signals with turn lanes; the forecast model keeps learning from mixed traffic only, decided 2026-12-20.)
27. **Test network-wide coordination** — does congestion propagate, how does the controller respond. *Done when:* controller evaluated under at least one spillback scenario. (Decision 0025: the scenario `grid-jam`, the grid with 400-600 cars per hour at each entry, chosen 2026-12-21; `compare` measures how far jams spread.)

## Phase 8 — Evaluation and GitHub release
Goal: Prove performance and make it easy for anyone to explore.

28. **Build experiment comparison** — fixed-time, reactive, predictive under matched demand and seeds. *Done when:* comparison tables and charts generate automatically. (Decision 0026, choice A: `python -m traffic_simulation.experiment` runs all six controllers on `varied`, `grid` and `grid-jam` under Krauss and IDM and writes the tables, charts and a list of where `predictive` does not clearly win; the final run on the 20 test seeds, made once, is in `docs/results/step-28/`.)
29. **Add a browser demo mode** — load recorded results without a live SUMO backend. *Done when:* a visitor can explore the dashboard without installing anything. (Decision 0028, approved 2026-12-24: nine recorded hours and one recorded round of the game on GitHub Pages, next to the averages of step 28.)
30. **Finalize GitHub release** — automated tests, setup instructions, architecture diagram, screenshots, demo video. *Done when:* a fresh checkout reproduces a benchmark and the README links to a working demo. (Done 2026-12-24; no license, by the maintainer's choice.)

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
