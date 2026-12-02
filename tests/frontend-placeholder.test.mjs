// The dashboard's placeholder data must stay contract-valid, so swapping in live
// data later (step 12) cannot break the UI's assumptions about shapes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const ajv = new Ajv2020({ strict: true });
addFormats(ajv);
const validateRun = ajv.compile(read('../packages/contracts/schemas/SimulationRun.schema.json'));
const validateObservation = ajv.compile(read('../packages/contracts/schemas/TrafficObservation.schema.json'));
const data = read('../apps/frontend/src/data/placeholder.json');

test('placeholder data is labelled synthetic', () => {
  assert.match(data._note, /^SYNTHETIC/);
});

test('placeholder runs are valid SimulationRun payloads', () => {
  for (const run of [data.run, ...data.recentRuns]) {
    assert.equal(validateRun(run), true, JSON.stringify(validateRun.errors));
  }
  assert.equal(new Set(data.recentRuns.map((run) => run.run_id)).size, data.recentRuns.length);
});

test('placeholder observations are valid TrafficObservation payloads', () => {
  for (const observation of data.observations) {
    assert.equal(validateObservation(observation), true, JSON.stringify(validateObservation.errors));
    assert.equal(observation.run_id, data.run.run_id);
    assert.ok(observation.queue_length_vehicles <= observation.vehicle_count, observation.lane_id);
  }
  const ids = data.observations.map((observation) => observation.observation_id);
  assert.equal(new Set(ids).size, ids.length);
});

test('UI-only shapes are consistent with the observations', () => {
  const intersections = new Set(data.observations.map((observation) => observation.intersection_id));
  assert.deepEqual(new Set(data.signals.map((signal) => signal.intersection_id)), intersections);
  for (const signal of data.signals) assert.match(signal.state, /^[GgyrRuoO]+$/);
  for (const point of data.queueHistory) {
    for (const id of intersections) assert.ok(Number.isInteger(point[id]) && point[id] >= 0, `${id} at ${point.simulation_time_s}`);
  }
});

test('every placeholder lane is drawn on the corridor map, ending at its intersection', () => {
  const corridor = read('../apps/frontend/src/data/networks/corridor-3.json');
  const laneEnds = new Map(corridor.edges.flatMap((edge) => edge.lanes.map((lane) => [lane, edge.to])));
  for (const observation of data.observations) {
    assert.equal(laneEnds.get(observation.lane_id), observation.intersection_id, observation.lane_id);
  }
  const signals = corridor.nodes.filter((node) => node.kind === 'signal').map((node) => node.id).sort();
  assert.deepEqual(signals, ['J1', 'J2', 'J3']);
});
