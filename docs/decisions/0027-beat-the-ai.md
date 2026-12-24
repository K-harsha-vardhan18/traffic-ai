# 0027 — "Beat the AI": a game at one junction

Status: **accepted** 2026-12-24 (approved by the maintainer). Adds three contracts (section 3).
Covers step 25a: "The player controls the signals of one junction in the browser and the predictive controller
plays the same scenario and seed; the lower total delay wins. *Done when:* a player can finish a round in the
browser, watch the traffic in the 2D animation and see both total delays for identical traffic."

## Purpose (maintainer, 2026-12-24)
Show that the model does about as well as, or better than, a person who sits at the signal all the time and
changes it. So: one mode, one junction, one person, against the complete AI with its trained forecast.

## Context
Runs cannot be played today: signal controllers live in the API process and the browser can only start, pause,
resume and stop a run; live updates have car counts per lane, no positions; runs play at 10x real time; every
network has at least three junctions.

## What was measured (prototype, on this machine)
One junction with four single-lane roads (300 m east and west, 250 m north and south, two greens), one minute
under fixed signals, then a round of 180 s. Base traffic is drawn per road (200-420 cars per hour), plus one or two
surges of 30-60 s. Seeds from 5001 on, which are in no split. "Careful player" is a simple rule standing in
for a person who never looks away: it sees the cars, and ends a green when no car is within 40 m of the stop
line and one waits elsewhere, with a second of reaction time. Real people were not tested.

**The contest**, 40 rounds, total delay per round (`predictive` with its trained forecast, no fallbacks):

| | Mean | Minus the AI (paired, 95%) | Beats the AI on |
| --- | ---: | ---: | ---: |
| `predictive` | 1,913 s | | |
| Careful player | 1,903 s | -11 s +- 104 | 23/40 |
| Fixed signals | 2,332 s | +419 s +- 121 | 4/40 |

So the AI is level with someone who never looks away, and clearly better than fixed signals. "Better than a
person" is not shown. Quieter and busier traffic (120-300, 300-520) gave the same picture on 20 rounds each
(without the trained forecast): the careful player won 9 and 5.

**The trained forecast on this junction.** `arrivals-2` never saw this road network, so by its own rule
`predictive` would use the last minute instead (decision 0021). The junction's roads have the length, lanes and
speed limit of the corridor's entry roads. Pass mark fixed before the check: at 60 s its average error must be
clearly lower than that of both simple forecasts. Error in cars, 40 rounds, the AI controlling the signals:

| Ahead | Arrivals | Model | Last minute (minus it) | Average since the start, up to 5 min (minus it) | Inside the 80% range |
| --- | ---: | ---: | ---: | ---: | ---: |
| 15 s | 1.42 | 0.95 | 1.24 (-0.29 +- 0.03) | 1.00 (-0.06 +- 0.02) | 82% |
| 30 s | 2.83 | 1.43 | 1.84 (-0.41 +- 0.05) | 1.54 (-0.11 +- 0.04) | 76% |
| 45 s | 4.22 | 1.85 | 2.34 (-0.49 +- 0.09) | 2.04 (-0.19 +- 0.07) | 77% |
| 60 s | 5.62 | 2.26 | 2.82 (-0.56 +- 0.13) | 2.54 (-0.28 +- 0.11) | 76% |

**Passed**, also on quieter and busier traffic (20 rounds each, every horizon). It expects about 10% too few cars
(-0.58 of 5.62 at 60 s). A better forecast did not shorten the delay on one junction: +35 s +- 102 against the
last minute (20 rounds). So the page must not say that the forecast is why the AI does well.

**The rest.** Both simulations together need a few seconds per round; a decision takes 13 ms. SUMO's time loss
per car plus its wait to enter, summed every second, is within about 6 s of SUMO's final figure (tripinfo) as
long as no cars are still waiting to enter; the prototype did not count those, the game must. Real positions
cost about 0.6 KB per second and junction; one per second, smoothed in the browser, looks right
(`artifacts/game-prototype/round.html`, a recorded round).

## Decisions

### 1. The round
- Its own junction and traffic, as measured above; not in the scenario list, so nothing else changes. No levels.
- Round number 1-999 is seed 5000 + number: a new split `game` in `seeds.py`, never used for training, tuning or
  results. Random by default; typing a number replays the same traffic, so friends can compare.
- The first minute runs under fixed signals in both simulations, unseen and unscored, so the round starts with
  traffic and the AI has a minute of sensor data. Then 180 s, at real time or at 2x, after a 3-2-1.
- Player and AI run side by side in two SUMO processes, second by second, with the same cars.
- The AI is `predictive` as it is, with `arrivals-2` switched on. The rule that it uses the model only on networks
  it was trained on stays for every run; the game gives an explicit permission for exactly its own junction. If
  the model cannot be loaded, it uses the last minute, and the page says so.

### 2. What the player may do
One button (or the space bar): **end this green**. Yellow and all-red follow by themselves. The limits are those
of every controller: a green lasts 5-60 s (an early press takes effect at 5 s; at 60 s it ends by itself). The
player is a `Controller` like the others, checked by `validate_commands`, but not in the catalog. It decides
every second, the AI every 5 s; the player sees the cars themselves, the AI only its sensors. The page says so.

### 3. New contracts (1.0.0 each; existing ones unchanged)
- **`GameRound`**: `game_id`, `round_number`, `speed` (1 or 2), `duration_s`, `status` (`ready`,
  `running`, `completed`, `abandoned`, `failed`), `forecast_model` (its version, or null), and `result` (null, or both total delays, cars per side and
  `winner`: `player`, `ai` or `draw`; equal to the whole second is a draw).
- **`GameCommand`**: `game_id`, `command_id`, `action` (`end_green`, `abandon`).
- **`GameUpdate`**: once per simulated second: `side`, `sequence`, `status`, `time_s`, the signal of each road, how
  long the green has lasted, both total delays, cars waiting to enter, and per car an id, x and y in metres from
  the middle of the junction, direction, length and type (car, truck, bus).

Real positions rather than positions guessed from lane counts: guesses would show queues that are not there,
and the player decides by what is on the screen. They go only to the game page, never to a controller.

### 4. API
`POST /v1/games` (creates the round and simulates the first minute), `POST /v1/games/{id}/commands`,
`WS /v1/games/{id}/live` (the round starts when the browser connects), `GET /v1/games/{id}`, and
`GET /v1/games/{id}/replay` (both sides, only after the end). A round counts as an active run
(`TRAFFIC_MAX_ACTIVE_RUNS`), so by default it cannot start next to a running simulation. Without a browser for
15 s it is abandoned. No database: a round lives in memory, and only the latest finished one can be replayed.

### 5. The page "Play"
The junction from above (roads, signals, cars, queues) with the time left, both total delays and the button;
usable by keyboard and on a phone. During the round only the AI's delay is shown, not its junction, so it cannot
be copied. Afterwards: the winner, both delays, and a replay of both junctions side by side.

**A tally over all rounds**, because one round is mostly luck: rounds won by each side and the average delay of
each. It stays in the browser (`localStorage`), never on the server or among the evaluation results. A round given
up is not counted, but the page says how many there were.

A short note says what each side sees, what the prototype showed ("level with a simple rule that never looks
away"), and links to the step 28 results, which are the real evidence.

### 6. The online demo (step 29)
Not playable there, because it needs SUMO. The demo can show a recorded round with the same replay view; step 29
decides that.

## Considered and left out
- **The middle junction of the corridor:** a jam can reach the neighbours, so it is unclear which delay counts.
- **All three junctions of the corridor, or two modes:** tests how well one person can do three things at once,
  which is not the point.
- **Traffic levels:** the same picture on each; one is simpler.

## Done when (checks)
1. Same cars on both sides, and the player's round without any press equals a round in which every green lasts 60 s.
2. Live total delay equals SUMO's tripinfo within 1%, cars still waiting to enter included.
3. Presses: too early, during yellow, twice, after the end, on an unknown round; limits always kept.
4. The AI in a round makes the same decisions as `predictive` run on its own with the same cars, and uses
   `arrivals-2`; every other run on an unknown network still does not.
5. Contracts valid in Python and Node, with fixtures; test seeds and seeds of other splits cannot be played.
6. API: a full round over HTTP and WebSocket with real SUMO; abandoned when the browser leaves; the run limit.
7. In the browser, in Docker: a round played to the end, both delays, the replay and the tally; also at phone width.

## As built (2026-12-24)
- Code: `traffic_simulation/game.py` and `game.yaml` (junction and traffic), `traffic_api/games.py`, the page
  "Beat the AI" (`/play`). The forecast permission is `Controller.forecast_also_on`, set only by the game.
- `cars` in the result counts every car due by the end, so it is always the same on both sides.
- Leaving or reloading the page during a round gives it up, and the tally counts it as given up.
- In Docker, round 17 was played to the end at phone width: player 2,908 s, AI 3,237 s, the same AI delay as on
  the host. The player had only tapped about every 20 s without looking, so this win was luck. Over rounds
  101-140 (0 fallbacks) such blind timers lose clearly:

  | End every green after | Timer | AI | Difference | Timer wins |
  | --- | --- | --- | --- | --- |
  | 15 s | 1,858 s | 1,709 s | +149 s +- 124 | 14/40 |
  | 20 s | 1,960 s | 1,709 s | +251 s +- 102 | 7/40 |
  | 30 s | 2,142 s | 1,709 s | +433 s +- 131 | 7/40 |

## Known limits
- 180 s of traffic is short, so luck matters: one round says little about who is better, and a tally of a few
  rounds not much more.
- The player has better eyes (exact cars, every second), the AI more patience; it is a game, not an evaluation.
