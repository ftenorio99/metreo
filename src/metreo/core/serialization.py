"""Forma serializada (versionada) e forma de exibição do snapshot (SPEC-4).

Qualquer mudança na forma serializada exige subir `SCHEMA_VERSION`.
"""

import re
from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from typing import Any

from .drift import DriftCategory, DriftFinding
from .snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from .staleness import StalenessPolicy, evaluate_freshness
from .validation import SnapshotContractError, require_instance, to_utc

SCHEMA_VERSION = 1

_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
_SNAPSHOT_KEYS = frozenset(
    {
        "schema_version",
        "harness",
        "generation",
        "status",
        "status_at",
        "last_attempt_at",
        "last_success_at",
        "failure_reason",
        "drift_findings",
        "metrics",
    }
)
_METRIC_KEYS = frozenset(
    {
        "account",
        "limit_group",
        "window",
        "window_kind",
        "window_duration_seconds",
        "resets_at",
        "remaining_percent",
        "availability",
        "precision",
        "completeness",
        "source",
        "blocking",
        "observed_at",
    }
)
_FINDING_KEYS = frozenset({"path", "category", "expected", "found", "count"})


def to_dict(snapshot: CollectorSnapshot) -> dict[str, Any]:
    require_instance(snapshot, CollectorSnapshot, "snapshot")
    reason = snapshot.failure_reason
    return {
        "schema_version": SCHEMA_VERSION,
        "harness": snapshot.harness.value,
        "generation": snapshot.generation,
        "status": snapshot.status.value,
        "status_at": _format(snapshot.status_at),
        "last_attempt_at": _format(snapshot.last_attempt_at),
        "last_success_at": _format(snapshot.last_success_at),
        "failure_reason": None if reason is None else reason.value,
        "drift_findings": [_finding_to_dict(f) for f in snapshot.drift_findings],
        "metrics": [_metric_to_dict(m) for m in snapshot.metrics],
    }


def to_display_dict(
    snapshot: CollectorSnapshot,
    policies: Mapping[Harness, StalenessPolicy],
    now: datetime,
) -> dict[str, Any]:
    """Forma só de saída, com a atualidade calculada; nunca é gravada."""
    data = to_dict(snapshot)
    now = to_utc(now, "now")
    policy = policies.get(snapshot.harness)
    if policy is None:
        raise SnapshotContractError("falta a política do harness em 'policies'")
    data["generated_at"] = _format(now)
    for entry, metric in zip(data["metrics"], snapshot.metrics, strict=True):
        freshness = evaluate_freshness(metric, policy, now)
        entry["freshness"] = None if freshness is None else freshness.value
    return data


def from_dict(data: object) -> CollectorSnapshot:
    data = _object(data, _SNAPSHOT_KEYS, "snapshot")
    version = data["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        raise SnapshotContractError("versão desconhecida no campo 'schema_version'")
    harness = _member(data["harness"], Harness, "harness")
    reason = data["failure_reason"]
    return CollectorSnapshot(
        harness=harness,
        generation=data["generation"],
        status=_member(data["status"], CollectorStatus, "status"),
        status_at=_parse(data["status_at"], "status_at"),
        metrics=tuple(_metric_from_dict(m, harness) for m in _list(data["metrics"], "metrics")),
        last_attempt_at=_parse_optional(data["last_attempt_at"], "last_attempt_at"),
        last_success_at=_parse_optional(data["last_success_at"], "last_success_at"),
        failure_reason=None if reason is None else _member(reason, FailureReason, "failure_reason"),
        drift_findings=tuple(
            _finding_from_dict(f) for f in _list(data["drift_findings"], "drift_findings")
        ),
    )


def _metric_to_dict(metric: QuotaMetric) -> dict[str, Any]:
    identity = metric.identity
    return {
        "account": identity.account,
        "limit_group": identity.limit_group,
        "window": identity.window,
        "window_kind": identity.window_kind.value,
        "window_duration_seconds": identity.window_duration,
        "resets_at": _format(identity.resets_at),
        "remaining_percent": metric.remaining_percent,
        "availability": metric.availability.value,
        "precision": metric.precision.value,
        "completeness": metric.completeness.value,
        "source": metric.source.value,
        "blocking": metric.blocking.value,
        "observed_at": _format(metric.observed_at),
    }


def _metric_from_dict(data: object, harness: Harness) -> QuotaMetric:
    data = _object(data, _METRIC_KEYS, "metrics")
    identity = QuotaIdentity(
        harness=harness,
        account=data["account"],
        limit_group=data["limit_group"],
        window=data["window"],
        window_kind=_member(data["window_kind"], WindowKind, "window_kind"),
        window_duration=data["window_duration_seconds"],
        resets_at=_parse_optional(data["resets_at"], "resets_at"),
    )
    return QuotaMetric(
        identity=identity,
        remaining_percent=data["remaining_percent"],
        availability=_member(data["availability"], Availability, "availability"),
        precision=_member(data["precision"], Precision, "precision"),
        completeness=_member(data["completeness"], Completeness, "completeness"),
        source=_member(data["source"], Source, "source"),
        blocking=_member(data["blocking"], Blocking, "blocking"),
        observed_at=_parse_optional(data["observed_at"], "observed_at"),
    )


def _finding_to_dict(finding: DriftFinding) -> dict[str, Any]:
    return {
        "path": list(finding.path),
        "category": finding.category.value,
        "expected": None if finding.expected is None else list(finding.expected),
        "found": finding.found,
        "count": finding.count,
    }


def _finding_from_dict(data: object) -> DriftFinding:
    data = _object(data, _FINDING_KEYS, "drift_findings")
    expected = data["expected"]
    found = data["found"]
    return DriftFinding(
        path=tuple(_list(data["path"], "path")),
        category=_member(data["category"], DriftCategory, "category"),
        expected=None if expected is None else tuple(_list(expected, "expected")),
        found=None if found is None else require_instance(found, str, "found"),
        count=data["count"],
    )


def _object(data: object, keys: frozenset[str], field: str) -> dict[str, Any]:
    # A mensagem não diz qual chave sobrou: o nome recebido pode ser um segredo.
    if not isinstance(data, dict) or set(data) != keys:
        raise SnapshotContractError(f"chaves ausentes ou extras em '{field}'")
    return data


def _list(value: object, field: str) -> list[Any]:
    return require_instance(value, list, field)


def _member[E: Enum](value: object, enum: type[E], field: str) -> E:
    for member in enum:
        if isinstance(value, str) and member.value == value:
            return member
    raise SnapshotContractError(f"valor desconhecido no campo '{field}'")


def _format(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _parse(value: object, field: str) -> datetime:
    if not isinstance(value, str) or _TIMESTAMP.fullmatch(value) is None:
        raise SnapshotContractError(f"data inválida no campo '{field}'")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise SnapshotContractError(f"data inválida no campo '{field}'") from None


def _parse_optional(value: object, field: str) -> datetime | None:
    return None if value is None else _parse(value, field)
