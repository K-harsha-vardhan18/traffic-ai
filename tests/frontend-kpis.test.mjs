// Analytics charts (plan step 15, decision 0010): the dashboard's KPI sample is a valid
// TrafficKpis document, and selecting an intersection yields that intersection's series.
// Runs the TypeScript module directly (node --experimental-strip-types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { intersectionSeries, kpiIntersectionIds, pickIntersection } from '../apps/frontend/src/data/kpis.ts';

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const ajv = new Ajv2020({ strict: true });
addFormats(ajv);
const validate = ajv.compile(read('../packages/contracts/schemas/TrafficKpis.schema.json'));
const sample = read('../apps/frontend/src/data/kpis-sample.json');
const fixture = read('../packages/contracts/fixtures/TrafficKpis.json');

test('the dashboard KPI sample is a valid TrafficKpis document', () => {
  assert.equal(validate(sample), true, JSON.stringify(validate.errors));
  assert.equal(sample.run_id, read('../apps/frontend/src/data/placeholder.json').run.run_id);
  assert.equal(sample.windows.length, 10);
});

test('intersection ids come sorted numerically and selection falls back to the first', () => {
  const ids = kpiIntersectionIds(sample);
  assert.deepEqual(ids, ['J1', 'J2', 'J3']);
  assert.equal(pickIntersection(ids, 'J2'), 'J2');
  assert.equal(pickIntersection(ids, 'J9'), 'J1');
  assert.equal(pickIntersection(ids, null), 'J1');
  assert.equal(pickIntersection([], 'J1'), null);
  assert.deepEqual(kpiIntersectionIds({ ...sample, windows: [] }), []);
});

test('selecting an intersection yields exactly its numbers, one point per window', () => {
  for (const id of ['J1', 'J2', 'J3']) {
    const series = intersectionSeries(sample, id);
    assert.equal(series.intersectionId, id);
    assert.equal(series.points.length, sample.windows.length);
    series.points.forEach((point, index) => {
      const window = sample.windows[index];
      const source = window.intersections.find((i) => i.intersection_id === id);
      assert.deepEqual(point, {
        start_s: window.start_s, end_s: window.end_s, partial: window.partial,
        meanQueue: source.mean_queue_vehicles, maxQueue: source.max_queue_vehicles,
        arrivalRate: source.arrival_rate_vph, throughput: source.throughput_vph, meanDelay: source.mean_delay_s,
      });
    });
    assert.ok(series.latest.approaches.length > 0);
    assert.ok(series.latest.approaches.every((a) => a.intersection_id === id));
  }
  // Different intersections really do give different charts.
  const queues = (id) => intersectionSeries(sample, id).points.map((p) => p.meanQueue);
  assert.notDeepEqual(queues('J1'), queues('J2'));
  assert.notDeepEqual(queues('J2'), queues('J3'));
});

test('the approach table uses the newest complete window, not a partial one', () => {
  const growing = structuredClone(sample);
  const last = growing.windows[growing.windows.length - 1];
  growing.windows.push({ ...structuredClone(last), index: last.index + 1, start_s: last.end_s,
    end_s: last.end_s + 15, duration_s: 15, partial: true });
  growing.simulation_time_s = last.end_s + 15;
  assert.equal(validate(growing), true, JSON.stringify(validate.errors));
  const series = intersectionSeries(growing, 'J2');
  assert.equal(series.points.length, 11);
  assert.equal(series.points[10].partial, true);
  assert.equal(series.latest.end_s, last.end_s);
  assert.equal(series.latest.partial, false);
  // A report with only a partial window still has something to show.
  const first = { ...fixture, windows: [{ ...fixture.windows[0], partial: true }] };
  assert.equal(intersectionSeries(first, 'J1').latest.partial, true);
});

test('undefined delay stays null (a gap in the chart), never zero', () => {
  const edited = structuredClone(fixture);
  edited.windows[0].intersections[0].mean_delay_s = null;
  assert.equal(validate(edited), true);
  assert.equal(intersectionSeries(edited, edited.windows[0].intersections[0].intersection_id).points[0].meanDelay, null);
  assert.deepEqual(intersectionSeries(fixture, 'J404').points, []);
});
