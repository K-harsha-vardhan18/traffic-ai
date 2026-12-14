import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';

const root = new URL('../packages/contracts/', import.meta.url);
const ajv = new Ajv2020({ strict: true });
addFormats(ajv);
const read = (path) => JSON.parse(readFileSync(new URL(path, root), 'utf8'));

// Fixtures are <Name>.json plus optional variants <Name>.<variant>.json.
const schemaFiles = readdirSync(new URL('schemas/', root));
const schemaNames = schemaFiles.map((file) => file.replace('.schema.json', ''));
const fixtureFiles = readdirSync(new URL('fixtures/', root));
const fixturesFor = (name) => fixtureFiles.filter((file) => file.split('.')[0] === name);

test('every fixture belongs to a schema', () => {
  for (const file of fixtureFiles) assert.ok(schemaNames.includes(file.split('.')[0]), file);
});

for (const file of schemaFiles) {
  const name = file.replace('.schema.json', '');
  test(file, () => {
    const schema = read(`schemas/${file}`);
    const validate = ajv.compile(schema);
    const version = schema.properties.schema_version.const;
    assert.equal(schema.$id, `urn:traffic-ai:${name}:${version}`);
    assert.ok(fixturesFor(name).includes(`${name}.json`), `missing fixtures/${name}.json`);
    for (const fixtureFile of fixturesFor(name)) {
      const fixture = read(`fixtures/${fixtureFile}`);
      const label = `${fixtureFile}: `;
      assert.equal(validate(fixture), true, label + JSON.stringify(validate.errors));
      assert.equal(fixture.schema_version, version, label + 'fixture version');
      for (const field of schema.required) {
        const invalid = { ...fixture };
        delete invalid[field];
        assert.equal(validate(invalid), false, `${label}missing ${field}`);
      }
      for (const [key, value] of [['run_id', 'invalid'], ['schema_version', '99.0.0'], ['unknown', true]]) {
        assert.equal(validate({ ...fixture, [key]: value }), false, label + key);
      }
      // A payload labelled with an older version is not valid under this schema
      // (decision 0005): consumers upcast explicitly instead.
      if (version !== '1.0.0') {
        assert.equal(validate({ ...fixture, schema_version: '1.0.0' }), false, label + 'older version label');
      }
      for (const [key, spec] of Object.entries(schema.properties)) {
        if ('minimum' in spec || 'exclusiveMinimum' in spec) {
          assert.equal(validate({ ...fixture, [key]: -1 }), false, label + key);
        }
        if ('exclusiveMinimum' in spec) assert.equal(validate({ ...fixture, [key]: 0 }), false, label + key);
        if (spec.enum) assert.equal(validate({ ...fixture, [key]: 'invalid' }), false, label + key);
      }
    }
  });
}

test('pause and resume contracts (decision 0005)', () => {
  // Current version of each schema (SimulationRun moved on to 1.2.0 in decision 0008).
  const compile = (name) => {
    const schema = read(`schemas/${name}.schema.json`);
    return ajv.getSchema(schema.$id) ?? ajv.compile(schema);
  };
  const command = compile('SimulationCommand');
  const run = compile('SimulationRun');
  const baseCommand = read('fixtures/SimulationCommand.json');
  for (const action of ['start', 'pause', 'resume', 'stop']) {
    assert.equal(command({ ...baseCommand, action }), true, action);
  }
  assert.equal(command({ ...baseCommand, action: 'restart' }), false);
  const baseRun = read('fixtures/SimulationRun.json');
  for (const status of ['created', 'running', 'paused', 'completed', 'failed', 'cancelled']) {
    assert.equal(run({ ...baseRun, status }), true, status);
  }
});

test('SimulationUpdate nested rules (decision 0007)', () => {
  const validate = ajv.getSchema('urn:traffic-ai:SimulationUpdate:1.0.0') ?? ajv.compile(read('schemas/SimulationUpdate.schema.json'));
  const base = read('fixtures/SimulationUpdate.json');
  const withSignal = (change) => ({ ...base, intersections: [{ ...base.intersections[0], ...change }, ...base.intersections.slice(1)] });
  const withLane = (change) => ({ ...base, lanes: [{ ...base.lanes[0], ...change }, ...base.lanes.slice(1)] });
  assert.equal(validate(base), true, JSON.stringify(validate.errors));
  assert.equal(validate({ ...base, intersections: [], lanes: [] }), true, 'empty network is allowed');
  assert.equal(validate({ ...base, totals: { ...base.totals, average_completed_waiting_time_s: null } }), true, 'null wait before any trip completes');
  assert.equal(validate(withSignal({ signal_state: 'rrGx' })), false, 'unknown signal character');
  assert.equal(validate(withSignal({ signal_state: '' })), false, 'empty signal state');
  assert.equal(validate(withSignal({ phase_index: 1.5 })), false, 'fractional phase index');
  assert.equal(validate(withSignal({ extra: 1 })), false, 'unknown intersection field');
  assert.equal(validate(withLane({ queue_length_vehicles: -1 })), false, 'negative queue');
  assert.equal(validate(withLane({ observation_id: base.run_id })), false, 'unknown lane field');
  assert.equal(validate({ ...base, totals: { ...base.totals, extra: 0 } }), false, 'unknown totals field');
  assert.equal(validate({ ...base, sequence: -1 }), false, 'negative sequence');
});

test('SimulationRun 1.2.0 and ScenarioCatalog (decision 0008)', () => {
  const runSchema = read('schemas/SimulationRun.schema.json');
  const run = ajv.getSchema(runSchema.$id) ?? ajv.compile(runSchema);
  const base = read('fixtures/SimulationRun.json');
  const { controller_type, ...withoutController } = base;
  assert.equal(controller_type, 'fixed_time');
  assert.equal(run(withoutController), false, 'controller_type is required');
  assert.equal(run({ ...base, controller_type: '' }), false, 'empty controller_type');
  assert.equal(run({ ...base, controller_type: 'max_pressure' }), true, 'any registered name is allowed by the schema');

  const catalogSchema = read('schemas/ScenarioCatalog.schema.json');
  const catalog = ajv.getSchema(catalogSchema.$id) ?? ajv.compile(catalogSchema);
  const fixture = read('fixtures/ScenarioCatalog.json');
  assert.equal(catalog(fixture), true, JSON.stringify(catalog.errors));
  const scenario = fixture.scenarios[0];
  assert.equal(catalog({ ...fixture, scenarios: [{ ...scenario, intersections: 0 }] }), false, 'no intersections');
  assert.equal(catalog({ ...fixture, scenarios: [{ ...scenario, extra: 1 }] }), false, 'unknown scenario field');
  assert.equal(catalog({ ...fixture, controllers: [{ controller_type: 'fixed_time' }] }), false, 'controller needs a description');
});
