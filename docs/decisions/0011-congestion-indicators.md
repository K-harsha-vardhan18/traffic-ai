# 0011 — Congestion indicators: green / yellow / red from queue thresholds

Status: accepted 2026-12-11 (user-approved work item "do step 16"). No shared contract
changes: the levels are computed in the dashboard from `queue_length_vehicles`, which
`TrafficObservation` and `SimulationUpdate` already carry.

## Context
Plan step 16: "Add congestion indicators — green/yellow/red from defined queue thresholds.
*Done when:* a congested intersection is visibly highlighted." The Network map coloured lanes
on a four-band scale (0, 1–2, 3–4, 5+ vehicles), which turned almost every lane red in any
real run, so it could not tell a congested intersection from a busy one.

## Decision
**Measure:** the queue on one incoming lane, in halted vehicles (speed < 0.1 m/s, decision
0009). **An intersection takes the level of its longest incoming-lane queue.** A total over
approaches would hide one blocked approach behind empty ones, and a blocked approach is what
spills back (step 17).

| Level | Colour | Longest lane queue |
| --- | --- | --- |
| Free flow | green `#16a34a` | 0–7 veh |
| Busy | yellow `#f59e0b` | 8–15 veh |
| Congested | red `#dc2626` | 16+ veh |

**Why these numbers.** A queued car takes about 7.5 m (5 m length + 2.5 m gap, SUMO's
defaults). The corridor's shortest incoming lanes are 250 m (the N/S arms), which store about
33 vehicles. Yellow starts at about a quarter of that storage, red at about half: from there
on, one more cycle of arrivals with a short green can fill the lane. Worst-lane queue per
intersection in the registered scenarios (600 s, seed 42, sampled every second):

| Scenario | Median | 90th percentile | Max | Mostly |
| --- | --- | --- | --- | --- |
| low | 1–2 | 4–6 | 9 | green, sometimes yellow |
| medium | 18–21 | 25 | 31 | red |
| high | 22–23 | 26–27 | 38 | red |

`medium` is already above capacity (its scenario description says so), so red there is
correct. The same lane rule colours the map: each directed road takes the level of its
worst lane.

**Where it shows.** Network map: intersections get a ring in their level's colour, and busy and
congested ones get a halo. Congested halos pulse unless the user prefers reduced motion. Lanes
use the same three colours. Overview: each intersection card has a level badge and a red or
amber border, its lane bars use the lane's level, and a tile counts congested intersections.
Network page: the selected intersection has the badge. The thresholds live in one place
(`apps/frontend/src/data/congestion.ts`, `CONGESTION_THRESHOLDS`).

## Consequences
- **Fixed vehicle counts, not a fraction of lane storage.** The live messages carry no lane
  length. On networks with much shorter or longer lanes (step 26), revisit this and switch to
  occupancy (queue × 7.5 m ÷ lane length). Step 17's spillback definition needs lane storage
  anyway.
- **No hysteresis.** A queue moving around a threshold changes colour each update. That is
  acceptable on a 1 s view. Add hysteresis if indicators ever drive alerts or events.
- **Placeholder data changed.** The synthetic placeholder now shows all three levels (J1
  congested, J2 busy, J3 free). Two lane queues and the end of `queueHistory` were raised to
  match.
- **Tests.** `tests/frontend-congestion.test.mjs` (in `npm run test:contracts`) covers the
  thresholds and boundaries, rejects invalid queues, checks the worst-lane rule against a
  total, and checks the placeholder levels.
- **Checked live.** A browser-started `medium` run showed all three intersections yellow at
  t = 3:14 and red (pulsing) at t = 6:57, with longest queues of 22–23 vehicles.
