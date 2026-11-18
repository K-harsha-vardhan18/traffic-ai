# 0001 — Initial foundation

Status: initial baseline established under the user's initialization authorization.

Use independent Python packages plus an npm frontend workspace; JSON Schema Draft 2020-12
for shared contracts; PostgreSQL for future persistence; local HTTP control and JSONL replay
before introducing messaging infrastructure. This keeps dependency ownership independent
and avoids premature deployment machinery. XGBoost and TraCI are declared only in their
own modules. No optimizer library is selected. Initial schemas are v1.0.0.

Dependency manifests specify compatible ranges. The npm lockfile is generated. Python
environment locks remain future work; Python installs are not claimed to be fully
reproducible. SUMO binary and TraCI versions must match at integration time.

References: https://json-schema.org/draft/2020-12
https://fastapi.tiangolo.com/tutorial/first-steps/
https://vite.dev/guide/
