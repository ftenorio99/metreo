"""Dados sintéticos para os testes do contrato."""

from datetime import UTC, datetime, timedelta

from metreo.core.merge import CollectionResult
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)

T0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
RESET = T0 + timedelta(hours=3)
SECRET = "sk9Q7secretTOKEN123"


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def identity(**overrides) -> QuotaIdentity:
    fields = {
        "harness": Harness.CLAUDE_CODE,
        "limit_group": "default",
        "window": "5h",
        "window_kind": WindowKind.FIXED,
        "window_duration": 18000,
        "resets_at": RESET,
    }
    return QuotaIdentity(**(fields | overrides))


def weekly(**overrides) -> QuotaIdentity:
    return identity(**({"window": "7d", "window_duration": 604800} | overrides))


def metric(**overrides) -> QuotaMetric:
    fields = {
        "identity": identity(),
        "remaining_percent": 40,
        "availability": Availability.AVAILABLE,
        "precision": Precision.NATIVE,
        "completeness": Completeness.COMPLETE,
        "source": Source.CLAUDE_STATUSLINE,
        "blocking": Blocking.UNKNOWN,
        "observed_at": T0,
    }
    return QuotaMetric(**(fields | overrides))


def empty_metric(**overrides) -> QuotaMetric:
    fields = {
        "remaining_percent": None,
        "observed_at": None,
        "availability": Availability.UNAVAILABLE,
    }
    return metric(**(fields | overrides))


def result(status=CollectorStatus.OK, seconds=0, **overrides) -> CollectionResult:
    fields = {
        "harness": Harness.CLAUDE_CODE,
        "status": status,
        "attempted_at": at(seconds),
        "generation": 0,
    }
    if status is CollectorStatus.OK:
        fields["metrics"] = (metric(),)
    return CollectionResult(**(fields | overrides))
