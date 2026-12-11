// Congestion indicators (plan step 16, decision 0011): the thresholds, the worst-lane rule,
// and that the dashboard's placeholder data shows all three levels.
// Runs the TypeScript module directly (node --experimental-strip-types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  CONGESTION_LEVELS, CONGESTION_THRESHOLDS, congestionCounts, congestionLevel, intersectionCongestion, levelInfo,
} from '../apps/frontend/src/data/congestion.ts';

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const lane = (lane_id, intersection_id, queue_length_vehicles) => ({ lane_id, intersection_id, queue_length_vehicles });

test('thresholds: green below 8 vehicles, yellow 8-15, red from 16', () => {
  assert.deepEqual(CONGESTION_THRESHOLDS, { busyFrom: 8, congestedFrom: 16 });
  for (const q of [0, 1, 7]) assert.equal(congestionLevel(q), 'free', String(q));
  for (const q of [8, 12, 15]) assert.equal(congestionLevel(q), 'busy', String(q));
  for (const q of [16, 33, 200]) assert.equal(congestionLevel(q), 'congested', String(q));
});

test('invalid queue lengths are rejected, not coloured', () => {
  for (const q of [-1, Number.NaN, Number.POSITIVE_INFINITY]) assert.throws(() => congestionLevel(q), RangeError);
});

test('levels are green, yellow, red, with ranges that match the thresholds', () => {
  assert.deepEqual(CONGESTION_LEVELS.map((l) => [l.level, l.range]),
    [['free', '0–7'], ['busy', '8–15'], ['congested', '16+']]);
  assert.equal(levelInfo('free').colour, '#16a34a');
  assert.equal(levelInfo('busy').colour, '#f59e0b');
  assert.equal(levelInfo('congested').colour, '#dc2626');
});

test('an intersection takes the level of its worst lane, not of its total queue', () => {
  const result = intersectionCongestion([
    lane('A_J1_0', 'J1', 5), lane('B_J1_0', 'J1', 5), lane('C_J1_0', 'J1', 5), lane('D_J1_0', 'J1', 5),
    lane('A_J2_0', 'J2', 0), lane('B_J2_0', 'J2', 16),
    lane('A_J10_0', 'J10', 9),
  ]);
  assert.deepEqual(result.map((r) => r.intersectionId), ['J1', 'J2', 'J10']);        // numeric order
  const [j1, j2, j10] = result;
  assert.deepEqual(j1, { intersectionId: 'J1', level: 'free', worstLaneId: 'A_J1_0', worstQueue: 5, totalQueue: 20 });
  assert.deepEqual(j2, { intersectionId: 'J2', level: 'congested', worstLaneId: 'B_J2_0', worstQueue: 16, totalQueue: 16 });
  assert.equal(j10.level, 'busy');
  assert.deepEqual(congestionCounts(result), { free: 1, busy: 1, congested: 1 });
  assert.deepEqual(intersectionCongestion([]), []);
});

test('the placeholder dashboard shows one congested, one busy and one free intersection', () => {
  const { observations } = read('../apps/frontend/src/data/placeholder.json');
  const levels = Object.fromEntries(intersectionCongestion(observations).map((c) => [c.intersectionId, c.level]));
  assert.deepEqual(levels, { J1: 'congested', J2: 'busy', J3: 'free' });
});
