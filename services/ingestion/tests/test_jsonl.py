from __future__ import annotations

import json

import pytest

from traffic_ingestion.errors import JsonlError
from traffic_ingestion.jsonl import read_jsonl


def _write_lines(path, payloads):
    path.write_text(
        "\n".join(
            payload if isinstance(payload, str) else json.dumps(payload)
            for payload in payloads
        )
        + "\n",
        encoding="utf-8",
    )


def test_valid_jsonl(tmp_path, observation_payload):
    path = tmp_path / "observations.jsonl"
    _write_lines(path, [observation_payload])
    batch = read_jsonl(path)
    assert batch.received == 1
    assert len(batch.rows) == 1


def test_blank_lines_are_ignored(tmp_path, observation_payload):
    path = tmp_path / "observations.jsonl"
    path.write_text(
        "\n\n" + json.dumps(observation_payload) + "\n\n",
        encoding="utf-8",
    )
    batch = read_jsonl(path)
    assert batch.received == 1


def test_malformed_json_reports_line_number(tmp_path, observation_payload):
    path = tmp_path / "observations.jsonl"
    _write_lines(path, [observation_payload, '{"run_id":'])
    with pytest.raises(JsonlError, match=":2:"):
        read_jsonl(path)


def test_non_object_line_is_rejected(tmp_path):
    path = tmp_path / "observations.jsonl"
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(JsonlError, match="JSON object"):
        read_jsonl(path)


def test_empty_file_is_rejected(tmp_path):
    path = tmp_path / "observations.jsonl"
    path.write_text("\n\n", encoding="utf-8")
    with pytest.raises(JsonlError, match="no observations"):
        read_jsonl(path)


def test_duplicate_lines_are_deduplicated(tmp_path, observation_payload):
    path = tmp_path / "observations.jsonl"
    _write_lines(path, [observation_payload, observation_payload])
    batch = read_jsonl(path)
    assert batch.received == 2
    assert len(batch.rows) == 1
    assert batch.duplicates_within_batch == 1


def test_expected_run_mismatch(tmp_path, observation_payload):
    path = tmp_path / "observations.jsonl"
    _write_lines(path, [observation_payload])
    with pytest.raises(JsonlError):
        read_jsonl(
            path,
            expected_run_id="00000000-0000-4000-8000-000000000010",
        )
