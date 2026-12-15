"""Ingestion-specific exceptions with actionable messages."""

from __future__ import annotations


class IngestionError(Exception):
    """Base class for expected ingestion failures."""


class ContractValidationError(IngestionError):
    """A payload does not satisfy its canonical JSON Schema."""


class DomainValidationError(IngestionError):
    """A payload satisfies JSON Schema but violates a domain invariant."""


class BatchValidationError(IngestionError):
    """A batch is empty, mixes runs, or contains conflicting duplicates."""


class ObservationConflictError(IngestionError):
    """An observation conflicts with already persisted data."""


class ForecastConflictError(IngestionError):
    """A forecast conflicts with already persisted data."""


class RunConflictError(IngestionError):
    """A run ID already exists with different immutable configuration."""


class UnknownRunError(IngestionError):
    """An observation references a run that has not been registered."""


class InvalidRunStatusTransition(IngestionError):
    """A requested run lifecycle transition is not allowed."""


class JsonlError(IngestionError):
    """A JSON Lines input cannot be parsed or validated."""
