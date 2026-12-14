"""Run-directory protocol shared by the CLI and the API.

Order matters for live followers (traffic-ingestion follow):
``metadata.json`` (atomic, once SUMO has started) -> ``observations.jsonl``
(flushed every step) -> ``summary.json`` (atomic, only after observations.jsonl
is closed).
"""
import json
import os
from pathlib import Path


def row_writer(handle, validate=lambda row: None):
    """A function that checks one row and writes it to ``handle`` as a JSON line."""
    def write(row) -> None:
        validate(row)
        handle.write(json.dumps(row, allow_nan=False) + "\n")
    return write


def write_json_atomic(path: Path, value) -> None:
    """Write JSON to a temporary file, then rename, so readers never see a partial file."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(temporary, path)
