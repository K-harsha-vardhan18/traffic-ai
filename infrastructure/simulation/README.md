# SUMO runtime (containers)

Owner: Simulation. SUMO is pinned to **1.28.0** in the `worker` image of
`infrastructure/Dockerfile`, installed from the official `eclipse-sumo` wheel. That wheel is
the same Eclipse SUMO release as the `traci`/`sumolib` 1.28.0 client in `constraints.txt`, so
client and server versions always match. The image build prints `sumo --version` and
`netconvert --version`, so a wrong or broken SUMO fails the build.

`simulate-and-ingest.sh` is the worker's default command. It starts
`traffic_ingestion follow` and `traffic_simulation` as two processes on the same run
directory under `/runs`, so observations reach PostgreSQL while SUMO runs, without the
database ever being on the simulation's control path. Configure it with:

- `SCENARIO`: registered scenario name (`low`, `medium`, `high`; default `medium`)
- `RUN_NAME`: run directory name (default `<scenario>-<UTC timestamp>`; must be new)
- extra arguments: passed to `traffic_simulation`, e.g. `--duration 120 --seed 7`

```powershell
$env:SCENARIO = "medium"
docker compose --env-file .env -f infrastructure/compose.yaml --profile sim run --rm simulate
```

Upgrading SUMO means changing `eclipse-sumo`, `traci` and `sumolib` together in
constraints.txt, then rebuilding and re-running the full test suite. Recorded results are
only comparable within the same SUMO version. Containers run headless; use a host install
of SUMO for `--gui`.
