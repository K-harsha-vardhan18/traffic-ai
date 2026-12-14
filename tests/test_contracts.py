import copy
import json
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[1] / "packages/contracts"
SCHEMAS = sorted((ROOT / "schemas").glob("*.schema.json"))

@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.stem)
def test_contract(path):
    schema = json.loads(path.read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    fixture = json.loads((ROOT / "fixtures" / path.name.replace(".schema", "")).read_text())
    validator.validate(fixture)
    for field in schema["required"]:
        invalid = copy.deepcopy(fixture)
        del invalid[field]
        with pytest.raises(ValidationError):
            validator.validate(invalid)
    for key, value in [("run_id", "invalid"), ("schema_version", "99.0.0"), ("unknown", True)]:
        with pytest.raises(ValidationError):
            validator.validate(fixture | {key: value})
    for key, spec in schema["properties"].items():
        if "minimum" in spec or "exclusiveMinimum" in spec:
            with pytest.raises(ValidationError):
                validator.validate(fixture | {key: -1})
        if "enum" in spec:
            with pytest.raises(ValidationError):
                validator.validate(fixture | {key: "invalid"})
