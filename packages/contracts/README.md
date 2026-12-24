# Shared contracts

Versions are per schema (decision 0005). The version is the `schema_version` const and
the end of `$id`:

| Schema | Version |
| --- | --- |
| SimulationRun | 1.2.0 (adds `controller_type`, decision 0008; 1.1.0 added status `paused`) |
| SimulationCommand | 1.1.0 (adds actions `pause`, `resume`) |
| TrafficObservation | 1.0.0 |
| TrafficForecast | 2.0.0 (arrivals with a range instead of a queue length; decision 0017) |
| SignalDecision | 1.0.0 |
| SimulationUpdate | 1.0.0 (live WebSocket and `updates.jsonl` replay; decision 0007) |
| ScenarioCatalog | 1.0.0 (`GET /v1/scenarios`; decision 0008) |
| TrafficKpis | 1.0.0 (`GET /v1/runs/{run_id}/kpis` and `kpis.json`; decision 0010) |
| DetectorObservation | 1.0.0 (`detectors.jsonl`; decision 0014) |
| SignalObservation | 1.0.0 (`signals.jsonl`; decision 0016) |
| ForecastReport | 1.0.0 (`GET /v1/runs/{run_id}/forecasts` and `forecast_report.json`; decision 0018) |
| GameRound | 1.0.0 (`POST /v1/games`, `GET /v1/games/{game_id}`; decision 0027) |
| GameCommand | 1.0.0 (`POST /v1/games/{game_id}/commands`; decision 0027) |
| GameUpdate | 1.0.0 (`WS /v1/games/{game_id}/live` and `/replay`; decision 0027) |

Fixtures are `fixtures/<Name>.json` plus optional variants `fixtures/<Name>.<variant>.json`;
the contract tests validate all of them. `TrafficKpis.json` is a sample report from a
real 120 s `medium` corridor run (60 s windows) with a placeholder run id, and
`ForecastReport.json` one from a real 130 s `varied` run.

JSON Schema Draft 2020-12 is the authoritative language-neutral wire format.
Validate with format checking enabled (UUIDs included). Fixtures are synthetic,
not evidence that the named scenario or any service exists. All fields are required;
unknown fields are rejected. No generated Python/TypeScript models exist yet.

Initial contracts are established under the project initialization authorization.
Future changes require a proposal, affected producer/consumer review, and explicit
maintainer approval before modifying this package. See docs/interfaces.md.
