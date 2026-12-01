#!/bin/sh
# Run one simulation and ingest it into PostgreSQL live, as two processes.
# The follower is separate, so database writes never block the simulation.
#   SCENARIO  registered scenario name (default: medium)
#   RUN_NAME  output directory name under /runs (default: <scenario>-<UTC timestamp>)
# Extra arguments go to traffic_simulation (for example: --duration 120 --seed 7).
set -eu
scenario="${SCENARIO:-medium}"
run_dir="/runs/${RUN_NAME:-${scenario}-$(date -u +%Y%m%dT%H%M%SZ)}"
echo "run directory: ${run_dir}" >&2

python -m traffic_ingestion follow --run-dir "${run_dir}" --quiet &
follower=$!

simulation_status=0
python -m traffic_simulation --scenario "${scenario}" --output "${run_dir}" "$@" || simulation_status=$?

follower_status=0
wait "${follower}" || follower_status=$?

echo "simulation exit ${simulation_status}, ingestion exit ${follower_status}" >&2
if [ "${simulation_status}" -ne 0 ]; then exit "${simulation_status}"; fi
exit "${follower_status}"
