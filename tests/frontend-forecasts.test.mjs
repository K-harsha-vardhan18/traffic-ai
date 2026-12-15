// Forecasts page (plan step 20, decision 0018): the recorded sample is a valid ForecastReport, and
// predicted and real arrivals are placed at the time the forecast was for.
// Runs the TypeScript module directly (node --experimental-strip-types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { HORIZONS_S, approachForecasts, forecastIntersectionIds, forecastScores, pickHorizon, trafficNote }
  from '../apps/frontend/src/data/forecasts.ts';

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const ajv = new Ajv2020({ strict: true });
addFormats(ajv);
const validate = ajv.compile(read('../packages/contracts/schemas/ForecastReport.schema.json'));
const sample = read('../apps/frontend/src/data/forecast-sample.json');

test('the sample is a valid ForecastReport with every horizon the page offers', () => {
  assert.equal(validate(sample), true, JSON.stringify(validate.errors));
  assert.equal(sample.run_id, read('../apps/frontend/src/data/placeholder.json').run.run_id);
  assert.deepEqual(sample.horizons.map((h) => h.horizon_s), HORIZONS_S);
  assert.deepEqual(forecastIntersectionIds(sample), ['J1', 'J2', 'J3']);
});

test('points carry exactly the numbers of the chosen lane and horizon, at issue time + horizon', () => {
  for (const horizon of HORIZONS_S) {
    const entry = sample.horizons.find((h) => h.horizon_s === horizon);
    for (const id of ['J1', 'J2', 'J3']) {
      const approaches = approachForecasts(sample, horizon, id);
      assert.equal(approaches.length, 4);
      for (const { laneId, points, latest, checked } of approaches) {
        const lane = entry.lanes.find((l) => l.lane_id === laneId);
        assert.equal(lane.intersection_id, id);
        assert.deepEqual(points.map((p) => p.time_s), sample.issued_at_s.map((t) => t + horizon));
        for (const key of ['expected', 'low', 'high', 'actual']) assert.deepEqual(points.map((p) => p[key]), lane[key]);
        assert.deepEqual(latest, points.at(-1));
        assert.equal(checked.time_s, sample.simulation_time_s);     // known up to now, unknown after it
        for (const p of points) assert.equal(p.actual === null, p.time_s > sample.simulation_time_s);
      }
    }
  }
});

test('the last 15 min keep everything that is still ahead', () => {
  const [all] = approachForecasts(sample, 60, 'J2');
  const [recent] = approachForecasts(sample, 60, 'J2', 900);
  assert.ok(recent.points.length < all.points.length);
  assert.equal(recent.points[0].time_s, sample.simulation_time_s - 900);
  assert.deepEqual(recent.points.at(-1), all.points.at(-1));
  assert.deepEqual(recent.latest, all.latest);
});

test('before the first forecast there is nothing to draw and nothing to score', () => {
  const empty = { ...sample, simulation_time_s: 30, issued_at_s: [], horizons: sample.horizons.map((h) => ({
    ...h, scores: null, lanes: h.lanes.map((l) => ({ ...l, expected: [], low: [], high: [], actual: [] })) })) };
  assert.equal(validate(empty), true, JSON.stringify(validate.errors));
  for (const approach of approachForecasts(empty, 60, 'J1')) {
    assert.deepEqual([approach.points, approach.latest, approach.checked], [[], null, null]);
  }
  assert.equal(forecastScores(empty, 60), null);
  assert.ok(forecastScores(sample, 60).forecasts > 0);
  assert.equal(forecastScores(sample, 90), null);
});

test('an unknown horizon in the address falls back to 60 s', () => {
  assert.deepEqual(['15', '45', '7', null, 'x'].map(pickHorizon), [15, 45, 60, 60, 60]);
});

test('the page warns where the figures are no fair guide', () => {
  assert.equal(trafficNote('unseen'), null);
  assert.match(trafficNote('other'), /not trained on this scenario/);
  assert.match(trafficNote('training'), /trained on this scenario and seed/);
});
