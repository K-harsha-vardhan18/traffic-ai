"""Canonical JSON Schema loading and validation.

The shared schemas in packages/contracts are authoritative. This module never
copies or edits them; it loads the checked-in schema files at runtime.
Versions are per schema (decision 0005).
"""

from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from .errors import ContractValidationError

OBSERVATION_SCHEMA = "TrafficObservation.schema.json"
RUN_SCHEMA = "SimulationRun.schema.json"
FORECAST_SCHEMA = "TrafficForecast.schema.json"
# Version each schema file defines. Older SimulationRun payloads are upcast
# in validation.validate_run; other versions are rejected.
SCHEMA_VERSIONS = {OBSERVATION_SCHEMA: "1.0.0", RUN_SCHEMA: "1.2.0", FORECAST_SCHEMA: "2.0.0"}
RUN_SCHEMA_VERSION = SCHEMA_VERSIONS[RUN_SCHEMA]


def _find_default_schema_dir() -> Path:
    configured = os.environ.get("TRAFFIC_CONTRACTS_DIR")
    if configured:
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "packages" / "contracts" / "schemas"
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        "Could not locate packages/contracts/schemas. Run from an editable "
        "repository install, set TRAFFIC_CONTRACTS_DIR, or pass schema_dir."
    )


def schema_dir(explicit: str | Path | None = None) -> Path:
    """Return the directory containing the canonical schema files."""
    if explicit is not None:
        path = Path(explicit)
        if not path.is_dir():
            raise FileNotFoundError(f"Schema directory not found: {path}")
        return path
    return _find_default_schema_dir()


@lru_cache(maxsize=8)
def _validator_for_path(path: str) -> Draft202012Validator:
    schema = json.loads(Path(path).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validator_for(
    schema_name: str,
    explicit_dir: str | Path | None = None,
) -> Draft202012Validator:
    """Return a cached validator for a canonical schema filename."""
    path = schema_dir(explicit_dir) / schema_name
    if not path.is_file():
        raise FileNotFoundError(f"Schema not found: {path}")
    return _validator_for_path(str(path.resolve()))


def _format_error(error: ValidationError) -> str:
    location = ".".join(str(part) for part in error.absolute_path)
    prefix = f"{location}: " if location else ""
    return f"{prefix}{error.message}"


def validate_contract(
    schema_name: str,
    payload: Any,
    explicit_dir: str | Path | None = None,
) -> None:
    """Validate a payload and raise ContractValidationError on failure."""
    validator = validator_for(schema_name, explicit_dir)
    errors = sorted(
        validator.iter_errors(payload),
        key=lambda error: list(error.absolute_path),
    )
    if errors:
        details = "; ".join(_format_error(error) for error in errors[:3])
        raise ContractValidationError(
            f"{schema_name.removesuffix('.schema.json')} payload is invalid: {details}"
        )
