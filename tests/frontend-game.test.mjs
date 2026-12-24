// "Beat the AI" (plan step 25a, decision 0027): moving cars between two seconds, the round number and the tally.
// Runs the TypeScript module directly (node --experimental-strip-types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EMPTY_TALLY, addResult, averageDelays, carsBetween, carsOutOfSight, greenPair, parseRound, parseTally, randomRound,
  roundsPlayed, standing } from '../apps/frontend/src/data/game.ts';

const car = (car_id, x_m, y_m, heading_deg) => ({ car_id, x_m, y_m, heading_deg, length_m: 5, type: 'car' });

test('cars move between two seconds and turn the short way round', () => {
  const before = [car('a', 0, 0, 350), car('gone', 1, 1, 0), car('b', 10, 20, 90)];
  const after = [car('a', 4, -8, 10), car('b', 10, 20, 90), car('new', 7, 7, 180)];
  assert.deepEqual(carsBetween(before, after, 0.25).map((c) => [c.car_id, c.x_m, c.y_m, c.heading_deg]),
    [['a', 1, -2, 355], ['b', 10, 20, 90], ['new', 7, 7, 180]]);
  assert.equal(carsBetween(before, after, 0.75)[0].heading_deg, 5);
  assert.deepEqual(carsBetween(before, after, 3), after);          // a late picture: stays at the last known place
  assert.deepEqual(carsBetween(before, after, -1)[0], before[0]);
});

test('cars out of sight count only when they drive towards the junction', () => {
  const cars = [car('n', -1.6, 120, 180), car('n-away', 1.6, 120, 0), car('n-near', -1.6, 60, 180), car('s', 1.6, -90, 359),
    car('e', 200, 1.6, 270), car('e2', 210, 1.6, 270), car('w', -150, -1.6, 90), car('w-away', -150, 1.6, 270)];
  assert.deepEqual(carsOutOfSight(cars, 130, 85), { north: 1, east: 2, south: 1, west: 1 });
});

test('round numbers', () => {
  assert.deepEqual(['1', ' 999 ', '042'].map(parseRound), [1, 999, 42]);
  for (const wrong of ['', '0', '1000', '-1', '1.5', '1e2', 'abc', '9001']) assert.equal(parseRound(wrong), null, wrong);
  assert.deepEqual([randomRound(() => 0), randomRound(() => 0.999999)], [1, 999]);
});

test('signals and standing', () => {
  const signals = (ns, ew) => ({ north: ns, south: ns, east: ew, west: ew });
  assert.deepEqual([greenPair(signals('green', 'red')), greenPair(signals('red', 'green')), greenPair(signals('red', 'yellow'))], ['ns', 'ew', null]);
  assert.equal(standing({ player: 100.4, ai: 1312 }), '1,212 s ahead of the AI');
  assert.equal(standing({ player: 20, ai: 8 }), '12 s behind the AI');
  assert.equal(standing({ player: 20.4, ai: 19.6 }), 'Level with the AI');       // equal to the whole second, as in the result
});

test('the tally adds finished rounds and survives bad storage', () => {
  const result = (winner, player, ai) => ({ winner, player: { total_delay_s: player, cars: 9, cars_finished: 5 }, ai: { total_delay_s: ai, cars: 9, cars_finished: 6 } });
  assert.equal(averageDelays(EMPTY_TALLY), null);
  const tally = [result('player', 100, 140), result('ai', 200, 100), result('draw', 60, 60)].reduce(addResult, { ...EMPTY_TALLY, abandoned: 2 });
  assert.deepEqual(tally, { won: 1, lost: 1, drawn: 1, abandoned: 2, playerDelayS: 360, aiDelayS: 300 });
  assert.equal(roundsPlayed(tally), 3);
  assert.deepEqual(averageDelays(tally), { player: 120, ai: 100 });
  assert.deepEqual(parseTally(JSON.stringify(tally)), tally);
  for (const bad of [null, '', '{', '[]', '{"won":1}', JSON.stringify({ ...tally, won: -1 }), JSON.stringify({ ...tally, won: '1' })]) {
    assert.deepEqual(parseTally(bad), EMPTY_TALLY, String(bad));
  }
});
