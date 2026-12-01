"""Streaming JSON Lines input for TrafficObservation batches."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ContractValidationError, DomainValidationError, JsonlError
from .validation import (
    ValidatedBatch,
    dedupe_validated_observations,
    validate_observation,
)


def read_jsonl(
    path: str | Path,
    expected_run_id: str | None = None,
    explicit_schema_dir: str | None = None,
) -> ValidatedBatch:
    """Read a UTF-8 JSONL file, validate each line, and deduplicate the batch.

    Blank lines are ignored. Each non-empty line must contain one canonical
    TrafficObservation object.
    """
    source = Path(path)
    rows: list[dict[str, Any]] = []
    try:
        with source.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise JsonlError(
                        f"{source}:{line_number}: invalid JSON: {exc.msg}"
                    ) from exc
                if not isinstance(payload, dict):
                    raise JsonlError(
                        f"{source}:{line_number}: each line must be a JSON object"
                    )
                try:
                    rows.append(
                        validate_observation(payload, explicit_schema_dir)
                    )
                except (ContractValidationError, DomainValidationError) as exc:
                    raise JsonlError(f"{source}:{line_number}: {exc}") from exc
    except FileNotFoundError as exc:
        raise JsonlError(f"Observation file not found: {source}") from exc

    if not rows:
        raise JsonlError(f"{source}: no observations found")

    try:
        return dedupe_validated_observations(rows, expected_run_id)
    except Exception as exc:
        if isinstance(exc, JsonlError):
            raise
        raise JsonlError(f"{source}: {exc}") from exc
