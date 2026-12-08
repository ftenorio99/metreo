"""Conversão da resposta do Codex app-server num resultado de coleta (SPEC-6).

Funções puras: nenhum processo, disco ou relógio. Nenhum valor da resposta entra em
mensagens; o `accountId` só sai daqui como pseudônimo.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from metreo.core.drift import DriftFinding, Field, MapOf, Obj, Scalar, check_shape
from metreo.core.merge import CollectionResult
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    SnapshotContractError,
    Source,
    WindowKind,
)

MAX_LIMITS = 64
_MAX_AMOUNT = 999_999_999  # `[1-9][0-9]{0,8}` do contrato de `window`
_GROUP = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_SLOTS = ("primary", "secondary")

# Campos conhecidos e não usados: trocados por `null` antes do schema drift.
_UNUSED_ROOT = ("rateLimitResetCredits", "rateLimitUpsell")
_UNUSED_LIMIT = (
    "limitName",
    "normalModelSlug",
    "credits",
    "individualLimit",
    "spendControlReached",
    "planType",
    "rateLimitReachedType",
)


def _unused() -> Field:
    # O valor é sempre `null` na verificação, então o tipo declarado não importa.
    return Field(Scalar("string", nullable=True), required=False)


_WINDOW = Obj(
    {
        "usedPercent": Field(Scalar("number")),
        "windowDurationMins": Field(Scalar("integer", nullable=True), required=False),
        "resetsAt": Field(Scalar("integer", nullable=True), required=False),
    },
    nullable=True,
)
_LIMIT = Obj(
    {
        "limitId": Field(Scalar("string", nullable=True), required=False),
        "primary": Field(_WINDOW, required=False),
        "secondary": Field(_WINDOW, required=False),
        **{name: _unused() for name in _UNUSED_LIMIT},
    }
)
SHAPE = Obj(
    {
        "rateLimits": Field(_LIMIT),
        "rateLimitsByLimitId": Field(MapOf(_LIMIT, nullable=True), required=False),
        "ordinaryUsageAllowed": Field(Scalar("boolean", nullable=True), required=False),
        "accountId": Field(Scalar("string", nullable=True), required=False),
        **{name: _unused() for name in _UNUSED_ROOT},
    }
)


def account_pseudonym(account_id: str) -> str:
    """`acct-` e os 16 primeiros hexadecimais do SHA-256; `surrogatepass` nunca falha."""
    digest = hashlib.sha256(account_id.encode("utf-8", "surrogatepass")).hexdigest()
    return f"acct-{digest[:16]}"


def failure_result(
    status: CollectorStatus,
    reason: FailureReason | None = None,
    *,
    attempted_at: datetime,
    generation: int,
) -> CollectionResult:
    """Resultado de `absent` ou `failed`, sem séries."""
    return CollectionResult(
        harness=Harness.CODEX_CLI,
        status=status,
        attempted_at=attempted_at,
        generation=generation,
        failure_reason=reason,
    )


def build_result(
    result: object, *, attempted_at: datetime, observed_at: datetime, generation: int
) -> CollectionResult:
    """Aplica schema drift, mapeamento e conta sobre o `result` da resposta 1."""

    def failed(reason: FailureReason, findings: tuple[DriftFinding, ...] = ()) -> CollectionResult:
        return CollectionResult(
            harness=Harness.CODEX_CLI,
            status=CollectorStatus.FAILED,
            attempted_at=attempted_at,
            generation=generation,
            failure_reason=reason,
            drift_findings=findings,
        )

    findings = check_shape(_blank_unused(result), SHAPE)
    if any(finding.category.is_breaking for finding in findings):
        return failed(FailureReason.SCHEMA_DRIFT, findings)
    assert isinstance(result, Mapping)  # sem quebra, a raiz é um objeto

    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping) and len(by_id) > MAX_LIMITS:
        return failed(FailureReason.INVALID_RESPONSE)

    limits = _limits(result)
    source_windows = sum(1 for _, limit in limits for slot in _SLOTS if limit.get(slot) is not None)
    if source_windows == 0:
        return CollectionResult(
            harness=Harness.CODEX_CLI,
            status=CollectorStatus.WAITING,
            attempted_at=attempted_at,
            generation=generation,
        )

    blocking = _blocking(result.get("ordinaryUsageAllowed"))
    account_id = result.get("accountId")
    account = account_pseudonym(account_id) if account_id else None
    candidates = [
        metric
        for group, limit in limits
        if group is not None
        for metric in _metrics(group, limit, account, blocking, observed_at)
    ]
    keys = (metric.identity.series_key for metric in candidates)
    counts = Counter(keys)
    metrics = tuple(metric for metric in candidates if counts[metric.identity.series_key] == 1)

    if not metrics:
        return failed(FailureReason.INVALID_RESPONSE)
    if blocking is Blocking.UNKNOWN and not any(metric.has_value for metric in metrics):
        return failed(FailureReason.INVALID_RESPONSE)
    return CollectionResult(
        harness=Harness.CODEX_CLI,
        status=CollectorStatus.OK,
        attempted_at=attempted_at,
        generation=generation,
        metrics=metrics,
        complete_listing=False,
        drift_findings=findings,
    )


def _blank_unused(result: object) -> object:
    """Cópia rasa com os campos conhecidos e não usados trocados por `null`."""
    if not isinstance(result, Mapping):
        return result
    blanked = {key: None if key in _UNUSED_ROOT else value for key, value in result.items()}
    if "rateLimits" in blanked:
        blanked["rateLimits"] = _blank_limit(blanked["rateLimits"])
    by_id = blanked.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping):
        blanked["rateLimitsByLimitId"] = {key: _blank_limit(value) for key, value in by_id.items()}
    return blanked


def _blank_limit(limit: object) -> object:
    if not isinstance(limit, Mapping):
        return limit
    return {key: None if key in _UNUSED_LIMIT else value for key, value in limit.items()}


def _valid_group(value: object) -> bool:
    return isinstance(value, str) and _GROUP.fullmatch(value) is not None


def _limits(result: Mapping) -> list[tuple[str | None, Mapping]]:
    """Limites considerados, com o grupo; `None` marca o limite de chave inválida."""
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping) and by_id:
        return [(key if _valid_group(key) else None, limit) for key, limit in by_id.items()]
    limit = result["rateLimits"]
    limit_id = limit.get("limitId")
    return [(limit_id if _valid_group(limit_id) else "default", limit)]


def _blocking(allowed: object) -> Blocking:
    if allowed is False:
        return Blocking.BLOCKED
    if allowed is True:
        return Blocking.FREE
    return Blocking.UNKNOWN


@dataclass(frozen=True)
class _Window:
    name: str
    duration: int | None
    kind: WindowKind


def _window(minutes: int | None) -> _Window | None:
    """Nome da janela pela tabela de `windowDurationMins`; `None` omite a série."""
    if minutes is None:
        return _Window("unknown", None, WindowKind.UNKNOWN)
    if minutes <= 0:
        return None
    if minutes % 1440 == 0:
        amount, unit = minutes // 1440, "d"
    elif minutes % 60 == 0:
        amount, unit = minutes // 60, "h"
    else:
        amount, unit = minutes, "m"
    if amount > _MAX_AMOUNT:
        return None
    return _Window(f"{amount}{unit}", minutes * 60, WindowKind.FIXED)


_OMIT = object()


def _resets_at(value: int | None) -> object:
    if value is None:
        return None
    if value <= 0:
        return _OMIT
    try:
        return datetime.fromtimestamp(value, UTC)
    except OverflowError, ValueError, OSError:
        return _OMIT


def _metrics(
    group: str,
    limit: Mapping,
    account: str | None,
    blocking: Blocking,
    observed_at: datetime,
) -> list[QuotaMetric]:
    named = []
    for slot in _SLOTS:
        source = limit.get(slot)
        if source is None:
            continue
        window = _window(source.get("windowDurationMins"))
        if window is not None:
            named.append((slot, source, window))

    # A colisão é decidida antes das demais omissões, para o nome não depender delas.
    collided = len(named) == 2 and named[0][2].name == named[1][2].name
    metrics = []
    for slot, source, window in named:
        resets_at = _resets_at(source.get("resetsAt"))
        if resets_at is _OMIT:
            continue
        used = source["usedPercent"]
        remaining = 100 - used if 0 <= used <= 100 else None
        try:
            identity = QuotaIdentity(
                harness=Harness.CODEX_CLI,
                account=account,
                limit_group=f"{group}.{slot}" if collided else group,
                window=window.name,
                window_kind=window.kind,
                window_duration=window.duration,
                resets_at=resets_at,
            )
        except SnapshotContractError:
            continue
        has_value = remaining is not None
        metrics.append(
            QuotaMetric(
                identity=identity,
                remaining_percent=remaining,
                availability=Availability.AVAILABLE if has_value else Availability.UNAVAILABLE,
                precision=Precision.NATIVE,
                completeness=Completeness.COMPLETE,
                source=Source.CODEX_APP_SERVER,
                blocking=blocking,
                observed_at=observed_at if has_value else None,
            )
        )
    return metrics
