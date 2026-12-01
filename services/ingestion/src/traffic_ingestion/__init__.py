"""Validated TrafficObservation ingestion and historical queries.

Canonical JSON Schemas in packages/contracts are authoritative. This package
validates v1.0.0 payloads before persistence and never changes their fields.
"""

from .errors import (
    BatchValidationError,
    ContractValidationError,
    DomainValidationError,
    IngestionError,
    InvalidRunStatusTransition,
    JsonlError,
    ObservationConflictError,
    RunConflictError,
    UnknownRunError,
)
from .follow import FollowProgress, JsonlTail, follow_run
from .jsonl import read_jsonl
from .repository import (
    IngestResult,
    RunRegistration,
    connect,
    get_run,
    get_run_metadata,
    ingest_jsonl,
    ingest_observations,
    latest_observations,
    list_runs,
    query_observations,
    query_observations_page,
    recent_observations,
    register_run,
    run_statistics,
    store_run_metadata,
    update_run_status,
)
from .validation import (
    ValidatedBatch,
    dedupe_validated_observations,
    validate_observation,
    validate_observation_batch,
    validate_run,
)

__all__ = [
    "BatchValidationError",
    "ContractValidationError",
    "DomainValidationError",
    "FollowProgress",
    "IngestResult",
    "IngestionError",
    "InvalidRunStatusTransition",
    "JsonlError",
    "JsonlTail",
    "ObservationConflictError",
    "RunConflictError",
    "RunRegistration",
    "UnknownRunError",
    "ValidatedBatch",
    "connect",
    "dedupe_validated_observations",
    "follow_run",
    "get_run",
    "get_run_metadata",
    "ingest_jsonl",
    "ingest_observations",
    "latest_observations",
    "list_runs",
    "query_observations",
    "query_observations_page",
    "read_jsonl",
    "recent_observations",
    "register_run",
    "run_statistics",
    "store_run_metadata",
    "update_run_status",
    "validate_observation",
    "validate_observation_batch",
    "validate_run",
]
