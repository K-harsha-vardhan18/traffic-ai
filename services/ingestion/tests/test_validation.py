from __future__ import annotations

import copy

import pytest

from traffic_ingestion.errors import (
    BatchValidationError,
    ContractValidationError,
    DomainValidationError,
)
from traffic_ingestion.validation import (
    validate_observation,
    validate_observation_batch,
    validate_run,
)


def test_canonical_observation_validates(observation_payload):
    result = validate_observation(observation_payload)
    assert result == observation_payload
    assert result["run_id"] == "00000000-0000-4000-8000-000000000001"
    assert result["observation_id"] == "00000000-0000-4000-8000-000000000002"


def test_unknown_field_is_rejected(observation_payload):
    with pytest.raises(ContractValidationError):
        validate_observation(observation_payload | {"occupancy": 5})


def test_missing_field_is_rejected(observation_payload):
    payload = copy.deepcopy(observation_payload)
    del payload["mean_speed_mps"]
    with pytest.raises(ContractValidationError):
        validate_observation(payload)


def test_unsupported_schema_version_is_rejected(observation_payload):
    with pytest.raises(ContractValidationError):
        validate_observation(observation_payload | {"schema_version": "2.0.0"})


def test_invalid_uuid_is_rejected(observation_payload):
    with pytest.raises(ContractValidationError):
        validate_observation(observation_payload | {"run_id": "not-a-uuid"})


def test_queue_cannot_exceed_vehicle_count(observation_payload):
    with pytest.raises(DomainValidationError):
        validate_observation(
            observation_payload | {"vehicle_count": 2, "queue_length_vehicles": 3}
        )


def test_empty_lane_requires_zero_speed(observation_payload):
    with pytest.raises(DomainValidationError):
        validate_observation(
            observation_payload
            | {
                "vehicle_count": 0,
                "queue_length_vehicles": 0,
                "mean_speed_mps": 0.5,
            }
        )


@pytest.mark.parametrize("field", ["simulation_time_s", "interval_s", "mean_speed_mps"])
def test_non_finite_numbers_are_rejected(observation_payload, field):
    for value in (float("nan"), float("inf")):
        with pytest.raises(DomainValidationError):
            validate_observation(observation_payload | {field: value})


def test_boolean_count_is_rejected(observation_payload):
    with pytest.raises((ContractValidationError, DomainValidationError)):
        validate_observation(observation_payload | {"vehicle_count": True})


def test_count_must_fit_postgres_integer(observation_payload):
    with pytest.raises(DomainValidationError):
        validate_observation(
            observation_payload
            | {
                "vehicle_count": 2**31,
                "queue_length_vehicles": 0,
            }
        )


def test_exact_batch_duplicate_is_deduplicated(observation_payload):
    batch = validate_observation_batch(
        [observation_payload, copy.deepcopy(observation_payload)]
    )
    assert batch.received == 2
    assert len(batch.rows) == 1
    assert batch.duplicates_within_batch == 1


def test_conflicting_observation_id_in_batch_is_rejected(
    observation_payload, make_observation
):
    changed = make_observation(mean_speed_mps=9.0)
    with pytest.raises(BatchValidationError):
        validate_observation_batch([observation_payload, changed])


def test_duplicate_natural_key_with_different_id_is_rejected(
    observation_payload, make_observation
):
    different_id = make_observation(
        observation_id="00000000-0000-4000-8000-000000000099"
    )
    with pytest.raises(BatchValidationError):
        validate_observation_batch([observation_payload, different_id])


def test_mixed_runs_are_rejected(observation_payload, make_observation):
    other_run = make_observation(
        run_id="00000000-0000-4000-8000-000000000010",
        observation_id="00000000-0000-4000-8000-000000000099",
    )
    with pytest.raises(BatchValidationError):
        validate_observation_batch([observation_payload, other_run])


def test_expected_run_mismatch_is_rejected(observation_payload):
    with pytest.raises(BatchValidationError):
        validate_observation_batch(
            [observation_payload],
            expected_run_id="00000000-0000-4000-8000-000000000010",
        )


def test_canonical_run_validates(run_payload):
    assert validate_run(run_payload) == run_payload


def test_step_length_cannot_exceed_duration(run_payload):
    with pytest.raises(DomainValidationError):
        validate_run(run_payload | {"duration_s": 1, "step_length_s": 2})


def test_invalid_run_status_is_rejected(run_payload):
    with pytest.raises(ContractValidationError):
        validate_run(run_payload | {"status": "stalled"})


def test_paused_status_is_valid_at_current_version(run_payload):
    assert run_payload["schema_version"] == "1.2.0"
    assert validate_run(run_payload | {"status": "paused"})["status"] == "paused"


def legacy(run_payload, version, **changes):
    """The same run as an older SimulationRun version (no controller_type before 1.2.0)."""
    old = {k: v for k, v in run_payload.items() if k != "controller_type"}
    return old | {"schema_version": version} | changes


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_older_runs_are_upcast_with_fixed_time(run_payload, version):
    assert validate_run(legacy(run_payload, version, status="running")) == run_payload | {"status": "running"}


def test_paused_is_upcast_from_1_1_0(run_payload):
    assert validate_run(legacy(run_payload, "1.1.0", status="paused"))["status"] == "paused"


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_older_run_with_controller_type_is_rejected(run_payload, version):
    with pytest.raises(ContractValidationError, match="has no controller_type"):
        validate_run(run_payload | {"schema_version": version})


def test_controller_type_is_required_at_1_2_0(run_payload):
    with pytest.raises(ContractValidationError):
        validate_run({k: v for k, v in run_payload.items() if k != "controller_type"})


def test_paused_labelled_1_0_0_is_rejected(run_payload):
    with pytest.raises(ContractValidationError, match="has no status 'paused'"):
        validate_run(run_payload | {"schema_version": "1.0.0", "status": "paused"})


@pytest.mark.parametrize("version", ["0.9.0", "1.3.0", "2.0.0", None, ["1.0.0"]])
def test_unsupported_run_versions_are_rejected(run_payload, version):
    with pytest.raises(ContractValidationError):
        validate_run(run_payload | {"schema_version": version})


def test_negative_seed_is_rejected(run_payload):
    with pytest.raises(ContractValidationError):
        validate_run(run_payload | {"seed": -1})


def test_bool_seed_is_rejected(run_payload):
    with pytest.raises((ContractValidationError, DomainValidationError)):
        validate_run(run_payload | {"seed": True})


def test_seed_must_fit_postgres_bigint(run_payload):
    with pytest.raises(DomainValidationError):
        validate_run(run_payload | {"seed": 2**63})


def test_legacy_run_with_non_string_status_is_a_contract_error(run_payload):
    with pytest.raises(ContractValidationError):
        validate_run(run_payload | {"schema_version": "1.0.0", "status": ["paused"]})


def test_schema_versions_match_schema_files():
    import json
    from traffic_ingestion.contracts import SCHEMA_VERSIONS, schema_dir

    for name, version in SCHEMA_VERSIONS.items():
        schema = json.loads((schema_dir() / name).read_text(encoding="utf-8"))
        assert schema["properties"]["schema_version"]["const"] == version, name
