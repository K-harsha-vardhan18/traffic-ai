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
      for (const [key, value] of [['run_id', 'invalid'], ['schema_version', '2.0.0'], ['unknown', true]]) {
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
  const compile = (name) => ajv.getSchema(`urn:traffic-ai:${name}:1.1.0`) ?? ajv.compile(read(`schemas/${name}.schema.json`));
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
