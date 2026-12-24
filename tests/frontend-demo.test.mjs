// The browser demo (plan step 29, decision 0028): the player, and that everything the demo opens exists.
// Runs the TypeScript modules directly (node --experimental-strip-types).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { HISTORY_POINTS, advance, historyAt, indexAt, pickRun, queuePoints, seek, toggle } from '../apps/frontend/src/data/player.ts';
import { CONTROLLERS, SCENARIOS } from '../apps/frontend/src/demo/words.ts';

const file = (path) => new URL(`../apps/frontend/${path}`, import.meta.url);
const read = (path) => JSON.parse(readFileSync(file(path), 'utf8'));
const unpack = (path) => JSON.parse(gunzipSync(readFileSync(file(`demo/${path}.json.gz`))));
const index = read('demo/index.json');
const at = (timeS, more = {}) => ({ timeS, endS: 3600, playing: true, speed: 10, ...more });

test('time runs at the chosen speed and stops at the end', () => {
  assert.equal(advance(at(600), 100).timeS, 601);
  assert.equal(advance(at(600, { speed: 60 }), 500).timeS, 630);
  assert.equal(advance(at(600, { playing: false }), 500).timeS, 600);
  assert.equal(advance(at(600), 3_600_000).timeS, 610);                 // the page was asleep: no jump
  assert.equal(advance(at(600), -5).timeS, 600);
  assert.deepEqual(advance(at(3599.9), 100), at(3600, { playing: false }));
});

test('play, pause and the slider', () => {
  assert.equal(toggle(at(600)).playing, false);
  assert.deepEqual(toggle(at(600, { playing: false })), at(600));
  assert.deepEqual(toggle(at(3600, { playing: false })), at(0));        // again from the start
  assert.equal(seek(at(600), 200).timeS, 200);                          // backwards too
  assert.deepEqual([seek(at(600), -5).timeS, seek(at(600), 9999).timeS], [0, 3600]);
  assert.equal(seek(at(600), 3600).playing, false);
  assert.equal(seek(at(3600, { playing: false }), 100).playing, false);
});

test('the picture for a time is the latest one before it', () => {
  const updates = [2, 4, 6, 8].map((simulation_time_s) => ({ simulation_time_s }));
  assert.deepEqual([0, 2, 3.9, 4, 7, 8, 99].map((t) => indexAt(updates, t)), [0, 0, 0, 1, 2, 3, 3]);
  assert.equal(indexAt(updates.slice(0, 1), 50), 0);
});

test('queue history is there at once for any moment', () => {
  const lane = (intersection_id, queue_length_vehicles) => ({ intersection_id, queue_length_vehicles });
  const points = queuePoints([{ simulation_time_s: 2, lanes: [lane('J1', 1), lane('J1', 2), lane('J2', 4)] }]);
  assert.deepEqual(points, [{ simulation_time_s: 2, J1: 3, J2: 4 }]);
  const many = Array.from({ length: 1800 }, (_, i) => i);
  assert.deepEqual(historyAt(many, 1), [0, 1]);
  assert.deepEqual([historyAt(many, 1799).length, historyAt(many, 1799)[0]], [HISTORY_POINTS, 1440]);
});

test('an unknown run in the address opens the first recording', () => {
  const runs = index.runs.map(({ run }) => run);
  assert.equal(pickRun(runs, null), runs[0]);
  assert.equal(pickRun(runs, 'nonsense'), runs[0]);
  assert.equal(pickRun(runs, ` ${runs[4].run_id} `), runs[4]);
  assert.deepEqual([runs[0].scenario_id, runs[0].controller_type], ['grid', 'predictive']);
});

test('every recording has its files, a name and an average', () => {
  const ajv = new Ajv2020({ strict: true });
  addFormats(ajv);
  const contract = (name) => ajv.compile(read(`../../packages/contracts/schemas/${name}.schema.json`));
  const [isRun, isUpdate] = [contract('SimulationRun'), contract('SimulationUpdate')];
  assert.equal(index.runs.length, 9);
  assert.deepEqual([...new Set(index.runs.map(({ run }) => run.scenario_id))], Object.keys(SCENARIOS));
  for (const { run } of index.runs) {
    const label = `${run.scenario_id}-${run.controller_type}`;
    assert.equal(isRun(run), true, label);
    assert.ok(CONTROLLERS[run.controller_type], label);
    assert.ok(index.test_results[run.scenario_id][run.controller_type].mean_delay_s > 0, label);
    for (const kind of ['kpis', 'forecasts']) assert.ok(existsSync(file(`demo/${label}/${kind}.json.gz`)), `${label} ${kind}`);
    const updates = unpack(`${label}/updates`);
    assert.equal(updates.length, 1800, label);
    for (const i of [0, 900, 1799]) assert.equal(isUpdate(updates[i]), true, `${label} ${i}`);
    assert.equal(updates.at(-1).simulation_time_s, run.duration_s, label);
  }
});

test('every page of the menu has its own file in the demo', () => {
  const menu = [...readFileSync(file('src/components/Layout.tsx'), 'utf8').matchAll(/\{ to: '\/(\w+)'/g)].map((m) => m[1]);
  const pages = readFileSync(file('vite.config.ts'), 'utf8').match(/PAGES = \[(.*)\]/)[1].match(/\w+/g);
  assert.ok(menu.length >= 5);
  assert.deepEqual([...pages].sort(), [...menu, '404'].sort());
});
