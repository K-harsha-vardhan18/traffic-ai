# Proposed architecture

This repository is a scaffold. Only API process liveness and a frontend placeholder run.
The following data flow is planned, not integrated:

React/TypeScript UI → FastAPI API → simulation run control
SUMO / TraCI → ingestion → PostgreSQL → XGBoost forecasting → optimization
optimization → simulation signal control; API → UI for read-side results.

Python 3.11+ packages isolate API, Simulation, Ingestion, Forecasting, and Optimization.
The frontend uses an npm workspace with Vite. Each Python module declares independent
dependencies so agents need not install ML or SUMO to work on API or contracts.
PostgreSQL is the proposed durable store. Local Compose currently defines only PostgreSQL.
No broker, distributed scheduler, solver library, authentication scheme, or cloud platform
is selected. Optimization has no algorithm dependency until a reviewed decision chooses one.

Simulation owns the SUMO process and TraCI connection. Its future runner must use a fixed
scenario, seed, duration and step length, capture SUMO/version metadata, and close TraCI
and terminate its owned process on completion, errors, and cancellation. The initial target
is three intersections; no network/scenario is delivered in this initialization.

Ingestion will validate schema/version and deduplicate observations before persistence.
Forecasting predicts the arrivals per lane within stated horizons, in memory during a run (decision 0018).
Optimization has a queueing model that predicts the cars on each road under a signal plan, from sensor
estimates and forecasts only (decision 0019). It will propose phase durations; Simulation must reject invalid, stale, or unsafe
transitions using the network's phase definitions and clearance rules. JSON Schema alone
cannot prove signal safety. No decision is applied to real roads.

Use synchronous HTTP/JSON for the initial control plane and JSON Lines files for the first
local simulation/ingestion boundary. Files enable deterministic replay without a broker.
Database tables, migration tooling, service deployment, and HTTP handlers other than health
remain future work. API is the future public boundary; browser clients do not access DB or
TraCI directly. CPU-heavy tasks must run outside the API request loop.

Shared JSON Schemas and synthetic fixtures support independent development. Run IDs isolate
simulations; simulation clocks are seconds from run start, never wall-clock timestamps.
Future persistent timestamps use UTC. Production security and deployment need a separate
review; current database credentials and loopback exposure are for local development only.
