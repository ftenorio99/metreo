"""Coincidência no tempo entre um sinal local e um incidente do provedor (F6/F7, issue #15).

Coincidir não indica causa: só diz que o incidente estava aberto no horário do sinal.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from metreo.core.bottleneck import has_renewed
from metreo.core.provider_health import (
    HARNESS_PROVIDER,
    ProviderHealth,
    ProviderIncident,
    has_valid_reading,
)
from metreo.core.snapshot import (
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    FailureReason,
    QuotaMetric,
)

MAX_SHOWN_INCIDENTS = 3


class SignalKind(StrEnum):
    COLLECTION_FAILURE = "collection_failure"
    BLOCKING = "blocking"


@dataclass(frozen=True, kw_only=True)
class Coincidence:
    """Um sinal local e os incidentes abertos no horário dele, o de início mais recente antes."""

    signal: SignalKind
    at: datetime
    incidents: tuple[ProviderIncident, ...]
    failure_reason: FailureReason | None = None
    limit_group: str | None = None
    window: str | None = None


def _blocked_at(snapshot: CollectorSnapshot, metric: QuotaMetric) -> datetime | None:
    """O horário da leitura que mostrou o bloqueio, não o do início dele."""
    if metric.observed_at is not None:
        return metric.observed_at
    if snapshot.status is CollectorStatus.OK:
        return snapshot.status_at
    return snapshot.last_success_at


def _signals(snapshot: CollectorSnapshot, now: datetime) -> list[tuple[datetime | None, dict]]:
    signals = []
    if snapshot.status is CollectorStatus.FAILED:
        details = {
            "signal": SignalKind.COLLECTION_FAILURE,
            "failure_reason": snapshot.failure_reason,
        }
        signals.append((snapshot.last_attempt_at, details))
    for metric in snapshot.metrics:
        if metric.blocking is Blocking.BLOCKED and not has_renewed(metric, now):
            details = {
                "signal": SignalKind.BLOCKING,
                "limit_group": metric.identity.limit_group,
                "window": metric.identity.window,
            }
            signals.append((_blocked_at(snapshot, metric), details))
    return signals


def find_coincidences(
    snapshot: CollectorSnapshot | None, health: ProviderHealth | None, now: datetime
) -> tuple[Coincidence, ...]:
    """Só com leitura de saúde válida agora, do provedor do harness, e sem margem de tempo."""
    if snapshot is None or not has_valid_reading(health, now):
        return ()
    if health.provider is not HARNESS_PROVIDER[snapshot.harness]:
        return ()
    found = []
    for at, details in _signals(snapshot, now):
        if at is None or at > now:
            continue
        incidents = [
            incident
            for incident in health.incidents
            if incident.started_at <= at
            and (incident.resolved_at is None or at < incident.resolved_at)
        ]
        if incidents:
            incidents.sort(key=lambda incident: incident.started_at, reverse=True)
            found.append(Coincidence(at=at, incidents=tuple(incidents), **details))
    return tuple(found)


def shown_incidents(
    health: ProviderHealth | None, coincidences: Iterable[Coincidence], now: datetime
) -> tuple[tuple[ProviderIncident, ...], int]:
    """Até 3 incidentes, primeiro os que coincidem e depois os abertos; e quantos sobraram."""
    if not has_valid_reading(health, now):
        return (), 0
    coinciding = {incident.id for item in coincidences for incident in item.incidents}
    candidates = [
        incident
        for incident in health.incidents
        if incident.id in coinciding or incident.resolved_at is None
    ]
    candidates.sort(key=lambda incident: incident.started_at, reverse=True)
    candidates.sort(key=lambda incident: incident.id not in coinciding)  # ordenação estável
    shown = tuple(candidates[:MAX_SHOWN_INCIDENTS])
    return shown, len(candidates) - len(shown)
