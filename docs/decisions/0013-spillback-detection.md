# 0013 — Spillback: road storage, queue extent and recorded events

Status: accepted 2026-12-11 (user-approved work item "start step 17"). No shared contract
changes: events are a run artifact (`spillback.json`), like `kpis.json` was in decision 0009.
Serving them over HTTP or storing them in PostgreSQL needs a contract, proposed separately.
(Decision 0012 is reserved for step 16a's demand-profile format.) Since decision 0015 runs can mix
vehicle types: storage and the blocked limit then count car lengths (7.5 m).

## Context
Plan step 17: "Track spillback conditions — measure downstream road storage, detect queues
approaching the upstream junction. *Done when:* spillback events are recorded with road and
timestamp." The planning review asked for a precise definition: "queue occupancy above X% of
link storage for more than N seconds". Spillback matters because a queue that reaches the
upstream junction blocks it (step 24 must avoid releasing traffic into it, step 27 evaluates
it). Vehicle counts (step 16's congestion levels) cannot tell this, because lanes have
different lengths.

## Decision
All measures are per **incoming lane** of a signalized intersection. A lane belongs to a
**road** (its edge, e.g. `J1_J2`), whose **upstream node** is a signal (`J1`) or a network
entry (`W`).

| Measure | Definition | Unit |
| --- | --- | --- |
| Lane length L | SUMO's lane length (stop line to the upstream end of the lane) | m |
| Jam spacing | Length + minGap of the scenario's vehicle type (`car`: 5 + 2.5) | m/veh |
| Storage | L ÷ jam spacing: how many standing vehicles fit | veh |
| Queue extent | Distance from the stop line to the back of the farthest-upstream halted vehicle (speed < 0.1 m/s) whose front is on the lane; 0 without halted vehicles; at most L | m |
| Occupancy | Queue extent ÷ L | 0–1 |
| Free space | L − queue extent; below one jam spacing, no vehicle can enter, so the upstream node is **blocked** | m |

**Spillback event**, per lane, with hysteresis so a queue moving with the signal cycle does
not start and end an event every few seconds:
- It **starts** at the first step whose occupancy is at least **0.90**, which leaves at most
  about 29 m (4 vehicles) free on the 286 m links between junctions.
- It **ends** at the first step whose occupancy is below **0.80**.
- It is **recorded** if it lasted at least **5 s**. An event still open when the run ends is
  recorded as `ongoing` (`end_s` null).

Each event has: `lane_id`, `road_id`, `upstream_node`, `upstream_kind` (`signal` or
`entry`), `intersection_id` (the downstream signal), `start_s`, `end_s`, `duration_s`,
`peak_occupancy`, `peak_queue_extent_m` and `blocked_s` (the seconds the free space was below
one jam spacing). A lane whose upstream node is an entry spills back out of the network:
vehicles cannot be inserted. That is recorded too, but marked `entry`, because only
`signal` events block another intersection.

**Times:** a step ending at t is sampled at t. `start_s` and `end_s` are such sample times,
and `duration_s = end_s − start_s`. For an ongoing event it is the last sample time + one step
− `start_s`.

`spillback.json` (CLI and API runs, written before `summary.json`) holds the parameters, every
lane's length, storage and peak occupancy, the events, and totals per lane.

## Why these numbers
Seed 42, 600 s, measured every second with the same queue-extent rule (lengths in m):

| Scenario | Max queue extent | Seconds at occupancy ≥ 0.9 (busiest lane) |
| --- | --- | --- |
| low | 66 on a 286 m link | 0 |
| medium | 284 of 286 on all four links between junctions; full on 4 arms | 248 (N3_J3) |
| high | full on every arm and entry; 284 of 286 on the links | 364 (N2_J2) |

`low` never comes close, and `medium` and `high` fill the links between junctions, so the
definition separates the scenarios clearly. With 0.95 instead of 0.90 the events would be
the same but somewhat shorter. The 5 s minimum and the 0.80 end threshold only merge
flickers; they change neither which roads spill back nor roughly when.

## How it is checked
1. **Hand-worked traces** (`services/simulation/tests/test_spillback.py`): start, end and
   hysteresis, the minimum duration, a run ending mid-event, blocked seconds, and an entry
   road versus a link.
2. **Against SUMO's own vehicle positions:** a real `high` run writes SUMO's FCD output
   (`--fcd-output` with `--precision 6`, written by SUMO itself, not over TraCI). The test
   recomputes every lane's queue extent at every step from that file. It requires that extent
   to equal the one the backend measured, to 1e-5 m, for all 7,200 lane-steps. FCD stamps a
   step with its start time, one step before the time TraCI reports, so the check shifts it
   by one step. The test also requires recorded events on links between junctions, with road
   and timestamp. A CLI `low` run writes `spillback.json` with no events.

## Results (seed 42, 600 s, CLI)

| Scenario | Events | Between junctions | At entries | Roads with events |
| --- | --- | --- | --- | --- |
| low | 0 | 0 | 0 | none |
| medium | 45 | 13 | 32 | all four links, N1/N2/N3 and S3 arms |
| high | 94 | 19 | 75 | every incoming road |

For example, in `medium` the link `J2_J1` first spills back into J2 from 317 s to 324 s:
peak queue extent 283.7 m of 285.6 m, J2 blocked for 5 s.

## Consequences
- **The backend reports two extra values per lane** (`queue_extent_m`, `length_m`) and exposes
  `lane_lengths` and `jam_spacing_m` after start. The vehicle length is fetched once per
  vehicle when it departs.
- **Parameters are fixed in code** (`SpillbackParameters`). A scenario-level override can come
  with step 16a's format change if needed.
- **One vehicle type is assumed for storage.** With a vehicle mix (16a), storage becomes an
  estimate; queue extent stays exact because it uses each vehicle's own length.
- **Not yet in the dashboard, the API or PostgreSQL.** That needs a contract. Steps 24 and 27
  will read the detector in memory.
