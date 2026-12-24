// "Beat the AI" (plan step 25a, decision 0027): everything about a round that is not drawing or fetching.
// Tested by tests/frontend-game.test.mjs, so imports must stay type-only.
import type { GameCar, GameResult, GameUpdate, Road } from '../contracts';

export const LAST_ROUND = 999;
export const SHORTEST_GREEN_S = 5;
export const LONGEST_GREEN_S = 60;

/** A round number typed by the player, or null if it is not one. */
export function parseRound(text: string): number | null {
  const value = Number(text.trim());
  return /^\d+$/.test(text.trim()) && value >= 1 && value <= LAST_ROUND ? value : null;
}

export const randomRound = (random: () => number = Math.random) => 1 + Math.floor(random() * LAST_ROUND);

/** The cars between two seconds. A car that has just entered appears where it is; one that has left is gone. */
export function carsBetween(before: GameCar[], after: GameCar[], fraction: number): GameCar[] {
  const f = Math.min(1, Math.max(0, fraction));
  const earlier = new Map(before.map((car) => [car.car_id, car]));
  return after.map((car) => {
    const from = earlier.get(car.car_id);
    if (!from) return car;
    const turn = ((car.heading_deg - from.heading_deg + 540) % 360) - 180;      // the short way round
    return { ...car, x_m: from.x_m + (car.x_m - from.x_m) * f, y_m: from.y_m + (car.y_m - from.y_m) * f,
             heading_deg: (from.heading_deg + turn * f + 360) % 360 };
  });
}

/** Cars driving towards the junction that are outside the picture, per road. */
export function carsOutOfSight(cars: GameCar[], halfWidthM: number, halfHeightM: number): Record<Road, number> {
  const count: Record<Road, number> = { north: 0, east: 0, south: 0, west: 0 };
  for (const { x_m: x, y_m: y, heading_deg: heading } of cars) {
    const towards = (degrees: number) => Math.abs(((heading - degrees + 540) % 360) - 180) < 45;
    if (y > halfHeightM && towards(180)) count.north += 1;
    if (y < -halfHeightM && towards(0)) count.south += 1;
    if (x > halfWidthM && towards(270)) count.east += 1;
    if (x < -halfWidthM && towards(90)) count.west += 1;
  }
  return count;
}

export const PAIRS = { ns: 'north and south', ew: 'east and west' } as const;

/** Which roads have green, or null while the signal changes. */
export function greenPair(signals: GameUpdate['signals']): keyof typeof PAIRS | null {
  return signals.north === 'green' ? 'ns' : signals.east === 'green' ? 'ew' : null;
}

/** "12 s ahead of the AI": less delay is better. */
export function standing(delay: GameUpdate['delay_s']): string {
  const gap = Math.round(delay.ai) - Math.round(delay.player);
  if (gap === 0) return 'Level with the AI';
  return gap > 0 ? `${gap.toLocaleString('en')} s ahead of the AI` : `${(-gap).toLocaleString('en')} s behind the AI`;
}

// ---------------------------------------------------------------- tally, kept in this browser only

export interface Tally {
  won: number;
  lost: number;
  drawn: number;
  abandoned: number;
  playerDelayS: number;     // sums over the finished rounds
  aiDelayS: number;
}

export const TALLY_KEY = 'traffic-ai:beat-the-ai';
export const EMPTY_TALLY: Tally = { won: 0, lost: 0, drawn: 0, abandoned: 0, playerDelayS: 0, aiDelayS: 0 };

/** What was stored, or an empty tally if it is missing or damaged. */
export function parseTally(text: string | null): Tally {
  try {
    const value = JSON.parse(text ?? 'null') as Record<string, unknown> | null;
    const keys = Object.keys(EMPTY_TALLY) as (keyof Tally)[];
    if (value && keys.every((key) => typeof value[key] === 'number' && Number.isFinite(value[key]) && (value[key] as number) >= 0)) {
      return Object.fromEntries(keys.map((key) => [key, value[key]])) as unknown as Tally;
    }
  } catch { /* damaged: start again */ }
  return EMPTY_TALLY;
}

export function addResult(tally: Tally, result: GameResult): Tally {
  return {
    ...tally,
    won: tally.won + Number(result.winner === 'player'), lost: tally.lost + Number(result.winner === 'ai'),
    drawn: tally.drawn + Number(result.winner === 'draw'),
    playerDelayS: tally.playerDelayS + result.player.total_delay_s, aiDelayS: tally.aiDelayS + result.ai.total_delay_s,
  };
}

export const roundsPlayed = (tally: Tally) => tally.won + tally.lost + tally.drawn;

/** Average total delay per round on each side, or null before the first finished round. */
export function averageDelays(tally: Tally): { player: number; ai: number } | null {
  const rounds = roundsPlayed(tally);
  return rounds ? { player: tally.playerDelayS / rounds, ai: tally.aiDelayS / rounds } : null;
}
