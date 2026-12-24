# syntax=docker/dockerfile:1
# Images for the Python services. Build context: the repository root.
# Every Python package is installed with constraints.txt, so versions are exact.
# SUMO is pinned via the official eclipse-sumo 1.28.0 wheel (same release as TraCI).

FROM python:3.12.10-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN useradd --create-home --uid 10001 app
COPY constraints.txt ./

# ---------------------------------------------------------------- simulation, ingestion, forecasting and optimization worker
FROM base AS worker
# Shared libraries the eclipse-sumo binaries link against (found with ldd); the slim
# base image does not include them. Versions follow the pinned Debian bookworm base.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libatomic1 libexpat1 libgl1 libx11-6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*
# Editable installs keep packages/contracts reachable from the module paths,
# which is how both modules locate the canonical JSON Schemas.
COPY packages/contracts packages/contracts
COPY database database
COPY services/simulation services/simulation
COPY services/ingestion services/ingestion
COPY services/forecasting services/forecasting
COPY services/optimization services/optimization
RUN pip install -c constraints.txt eclipse-sumo -e services/simulation -e services/ingestion \
    -e "services/forecasting[model]" -e services/optimization
# Fail the build if SUMO cannot run: no missing libraries, and both binaries execute.
# (No pipes here: in /bin/sh a pipe would take its exit status from the last command.)
RUN bin="$(python -c 'import sumo, os; print(os.path.join(sumo.SUMO_HOME, "bin"))')" \
    && ldd "$bin/sumo" "$bin/netconvert" > /tmp/ldd.txt \
    && ! grep "not found" /tmp/ldd.txt \
    && sumo --version > /tmp/sumo-version.txt \
    && netconvert --version > /tmp/netconvert-version.txt \
    && head -n 1 /tmp/sumo-version.txt /tmp/netconvert-version.txt \
    && grep -q "^Eclipse SUMO sumo 1.28.0" /tmp/sumo-version.txt \
    && grep -q "^Eclipse SUMO netconvert 1.28.0" /tmp/netconvert-version.txt \
    && rm /tmp/ldd.txt /tmp/sumo-version.txt /tmp/netconvert-version.txt
COPY infrastructure/simulation/simulate-and-ingest.sh /usr/local/bin/simulate-and-ingest
RUN chmod 0755 /usr/local/bin/simulate-and-ingest \
    && mkdir /runs && chown app:app /runs
USER app
VOLUME ["/runs"]
CMD ["simulate-and-ingest"]

# ---------------------------------------------------------------- API
# Built on the worker: the API starts and controls SUMO runs itself (decision 0006).
FROM worker AS api
USER root
COPY apps/api apps/api
RUN pip install -c constraints.txt -e apps/api
USER app
ENV TRAFFIC_RUNS_DIR=/runs
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
CMD ["uvicorn", "traffic_api.main:app", "--host", "0.0.0.0", "--port", "8000"]

# ---------------------------------------------------------------- full test suite (CI)
FROM worker AS test
USER root
COPY pyproject.toml ./
COPY apps/api apps/api
# Dashboard network layouts: tests/test_network_layouts.py checks them against the generator.
COPY apps/frontend/src/data/networks apps/frontend/src/data/networks
# Browser demo: tests/test_demo_recordings.py checks the recordings and the averages next to them.
COPY apps/frontend/demo apps/frontend/demo
COPY docs/results/step-28/summary.json docs/results/step-28/summary.json
COPY tests tests
RUN pip install -c constraints.txt -e ".[dev]" -e apps/api -e "services/ingestion[test]"
USER app
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider", "-ra", \
     "tests", "services/simulation/tests", "services/ingestion/tests", \
     "services/forecasting/tests", "services/optimization/tests", "apps/api/tests"]
