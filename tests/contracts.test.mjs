import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';

const root = new URL('../packages/contracts/', import.meta.url);
const ajv = new Ajv2020({ strict: true });
addFormats(ajv);
const read = (path) => JSON.parse(readFileSync(new URL(path, root), 'utf8'));
for (const file of readdirSync(new URL('schemas/', root))) {
  test(file, () => {
    const schema = read(`schemas/${file}`);
    const validate = ajv.compile(schema);
    const fixture = read(`fixtures/${file.replace('.schema', '')}`);
    assert.equal(validate(fixture), true, JSON.stringify(validate.errors));
    for (const field of schema.required) {
      const invalid = { ...fixture };
      delete invalid[field];
      assert.equal(validate(invalid), false, `Missing ${field}`);
    }
    for (const [key, value] of [['run_id', 'invalid'], ['schema_version', '2.0.0'], ['unknown', true]]) {
      assert.equal(validate({ ...fixture, [key]: value }), false);
    }
    for (const [key, spec] of Object.entries(schema.properties)) {
      if ('minimum' in spec || 'exclusiveMinimum' in spec) {
        assert.equal(validate({ ...fixture, [key]: -1 }), false, key);
      }
      if ('exclusiveMinimum' in spec) assert.equal(validate({ ...fixture, [key]: 0 }), false, key);
      if (spec.enum) assert.equal(validate({ ...fixture, [key]: 'invalid' }), false, key);
    }
  });
}
