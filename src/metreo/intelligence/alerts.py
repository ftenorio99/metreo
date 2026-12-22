"""Motor de alertas (F8, issue #16): funções puras sobre os registros e o estado lido.

Cada avaliação recebe os registros guardados e devolve os novos, já com os eventos ainda
disponíveis, além dos eventos gerados agora. As identidades chegam pseudonimizadas. Só uma
leitura válida (`available`, atual e de um snapshot `ok`) dispara ou encerra um alerta.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta

from metreo.core.alerts import (
    EVENT_RETENTION,
    AccountRecord,
    AlertKind,
    AlertRecord,
    EventRecord,
    IncidentRecord,
    PaceSetting,
    SeriesRecord,
)
from metreo.core.merge import RESET_TOLERANCE
from metreo.core.provider_health import (
    Provider,
    ProviderHealth,
    ProviderIncident,
    Severity,
    has_valid_reading,
)
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Harness,
    QuotaMetric,
    WindowKind,
)
from metreo.core.staleness import DEFAULT_POLICIES, Freshness, StalenessPolicy, evaluate_freshness
from metreo.core.validation import to_utc
from metreo.intelligence.sustainable_index import evaluate_sustainable_index

_CRITICAL = 10.0
_REARM = 11.0
# Largura da histerese do déficit, em pontos percentuais: igual à faixa de equilíbrio do ICS.
_PACE_BAND = 1.0
# Mesmas casas decimais do ICS, para o ruído de ponto flutuante não mudar o limite.
_DIGITS = 6
_STATE_RETENTION = timedelta(days=90)
_SEEN_REFRESH = timedelta(hours=24)


def evaluate_quota(
    records: Iterable[AlertRecord],
    snapshots: Mapping[Harness, CollectorSnapshot | None],
    now: datetime,
    *,
    deficit_threshold: float | None = None,
) -> tuple[tuple[AlertRecord, ...], tuple[EventRecord, ...]]:
    """Franquia crítica, bloqueio, renovação confirmada e déficit de ritmo.

    `deficit_threshold`, em pontos percentuais, liga o alerta de ritmo.
    """
    threshold = _threshold(deficit_threshold)
    now = to_utc(now, "now")
    records = tuple(records)
    series = {r.key: r for r in records if isinstance(r, SeriesRecord)}
    accounts = {r.key: r for r in records if isinstance(r, AccountRecord)}
    events: list[EventRecord] = []
    seen_series: set = set()
    seen_accounts: set = set()

    for harness in Harness:
        snapshot = snapshots.get(harness)
        if snapshot is None:
            continue
        policy = DEFAULT_POLICIES[harness]
        by_account: dict = {}
        for metric in snapshot.metrics:
            identity = metric.identity
            valid = _is_valid(snapshot, metric, policy, now)
            by_account.setdefault(identity.account, []).append((metric, valid))
            key = identity.series_key
            seen_series.add(key)
            old = series.get(key)
            if valid:
                new, kinds = _apply_reading(old, metric, policy, now, threshold)
                events.extend(
                    _event(
                        kind,
                        now,
                        harness=harness,
                        account=identity.account,
                        limit_group=identity.limit_group,
                        window=identity.window,
                    )
                    for kind in kinds
                )
            elif old is not None:
                new = _outdated(old, threshold)
            else:
                continue
            series[key] = _touch(old, new, now)

        for account, metrics in by_account.items():
            key = (harness, account)
            seen_accounts.add(key)
            old = accounts.get(key)
            blocking = _account_blocking(snapshot, metrics, policy, now)
            if blocking is not Blocking.UNKNOWN:
                blocked = blocking is Blocking.BLOCKED
                if blocked and old is not None and not old.blocked:
                    events.append(_event(AlertKind.BLOCKED, now, harness=harness, account=account))
                new = AccountRecord(
                    harness=harness, account=account, blocked=blocked, current=True, seen_at=now
                )
                if old is not None:
                    new = replace(new, seen_at=old.seen_at)
            elif old is not None:
                new = replace(old, current=False)
            else:
                continue
            accounts[key] = _touch(old, new, now)

    kept: list[AlertRecord] = []
    for key, record in series.items():
        if key not in seen_series:
            if now - record.seen_at > _STATE_RETENTION:
                continue
            record = _outdated(record, threshold)
        kept.append(record)
    for key, record in accounts.items():
        if key not in seen_accounts:
            if now - record.seen_at > _STATE_RETENTION:
                continue
            record = replace(record, current=False)
        kept.append(record)
    kept.extend(_available_events(records, now))
    kept.extend(events)
    if threshold is not None and kept:
        kept.append(PaceSetting())
    return tuple(kept), tuple(events)


def evaluate_incidents(
    records: Iterable[AlertRecord],
    health: Mapping[Provider, ProviderHealth | None],
    now: datetime,
) -> tuple[tuple[AlertRecord, ...], tuple[EventRecord, ...]]:
    """Abertura, mudança de severidade e resolução dos incidentes de cada provedor."""
    now = to_utc(now, "now")
    records = tuple(records)
    incidents = {r.key: r for r in records if isinstance(r, IncidentRecord)}
    events: list[EventRecord] = []
    seen: set = set()
    valid_providers: set = set()

    for provider in Provider:
        reading = health.get(provider)
        if not has_valid_reading(reading, now):
            continue
        valid_providers.add(provider)
        for incident in {i.id: i for i in reading.incidents}.values():
            key = (provider, incident.id)
            seen.add(key)
            old = incidents.get(key)
            new, kind = _apply_incident(old, provider, incident, now)
            if kind is not None:
                events.append(
                    _event(
                        kind,
                        now,
                        provider=provider,
                        incident_id=incident.id,
                        severity=new.severity,
                    )
                )
            incidents[key] = _touch(old, new, now)

    kept: list[AlertRecord] = []
    for key, record in incidents.items():
        if key not in seen:
            if now - record.seen_at > _STATE_RETENTION:
                continue
            if record.provider in valid_providers:
                record = replace(record, listed=False, current=True)
            else:
                record = replace(record, current=False)
        kept.append(record)
    kept.extend(_available_events(records, now))
    kept.extend(events)
    return tuple(kept), tuple(events)


def _threshold(value: object) -> float | None:
    if value is None:
        return None
    # NaN e infinito falham na comparação; booleanos são inteiros e ficam de fora.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 < value <= 100:
        raise ValueError("limiar de déficit inválido")
    return float(value)


def _is_valid(
    snapshot: CollectorSnapshot, metric: QuotaMetric, policy: StalenessPolicy, now: datetime
) -> bool:
    return (
        snapshot.status is CollectorStatus.OK
        and metric.availability is Availability.AVAILABLE
        and evaluate_freshness(metric, policy, now) is Freshness.CURRENT
    )


def _apply_reading(
    old: SeriesRecord | None,
    metric: QuotaMetric,
    policy: StalenessPolicy,
    now: datetime,
    threshold: float | None,
) -> tuple[SeriesRecord, list[AlertKind]]:
    identity = metric.identity
    record = old or SeriesRecord(
        harness=identity.harness,
        account=identity.account,
        limit_group=identity.limit_group,
        window=identity.window,
        window_kind=identity.window_kind,
        resets_at=None,
        seen_at=now,
    )
    kinds: list[AlertKind] = []
    stored, received = record.resets_at, identity.resets_at
    fixed = identity.window_kind is WindowKind.FIXED
    advanced = (
        fixed
        and record.window_kind is WindowKind.FIXED
        and stored is not None
        and received is not None
        and received - stored > RESET_TOLERANCE
    )
    renewed = advanced and metric.observed_at >= stored
    cycle, active, fired = record.cycle, record.critical_active, record.critical_fired
    if renewed:
        kinds.append(AlertKind.WINDOW_RENEWED)
        cycle, active, fired = cycle + 1, False, False
    resets_at = stored if received is None else received
    # Sem horário na leitura, o guardado só define o ciclo enquanto não vence.
    has_cycle = fixed and (
        received is not None or (stored is not None and stored > metric.observed_at)
    )

    remaining = metric.remaining_percent
    if remaining > _REARM:
        active = False
        # Com ciclo definido, só um horário adiado antes de vencer rearma dentro do ciclo.
        if not has_cycle or (advanced and not renewed):
            fired = False
    elif remaining <= _CRITICAL:
        active = True
        if not fired:
            fired = True
            kinds.append(AlertKind.QUOTA_CRITICAL)

    pace_cycle, pace_current = record.pace_cycle, record.pace_current
    if threshold is not None:
        margin = evaluate_sustainable_index(metric, policy, now).margin
        pace_current = margin is not None
        if margin is not None:
            deficit = round(-margin, _DIGITS)
            if deficit >= threshold:
                if pace_cycle != cycle:
                    pace_cycle = cycle
                    kinds.append(AlertKind.PACE_DEFICIT)
            elif deficit <= round(threshold - _PACE_BAND, _DIGITS):
                pace_cycle = None

    new = replace(
        record,
        window_kind=identity.window_kind,
        resets_at=resets_at,
        cycle=cycle,
        critical_active=active,
        critical_fired=fired,
        pace_cycle=pace_cycle,
        current=True,
        pace_current=pace_current,
        reset_missing=received is None and stored is not None and stored <= metric.observed_at,
    )
    return new, kinds


def _outdated(record: SeriesRecord, threshold: float | None) -> SeriesRecord:
    """Sem leitura válida, as condições ficam como estão e deixam de ser atuais."""
    pace_current = record.pace_current if threshold is None else False
    return replace(record, current=False, pace_current=pace_current)


def _account_blocking(
    snapshot: CollectorSnapshot,
    metrics: list[tuple[QuotaMetric, bool]],
    policy: StalenessPolicy,
    now: datetime,
) -> Blocking:
    known = {m.blocking for m, valid in metrics if valid} - {Blocking.UNKNOWN}
    if known:
        return Blocking.BLOCKED if Blocking.BLOCKED in known else Blocking.FREE
    recent = timedelta(0) <= now - snapshot.status_at <= policy.max_age
    if snapshot.status is CollectorStatus.OK and recent:
        others = {m.blocking for m, valid in metrics if not valid} - {Blocking.UNKNOWN}
        if len(others) == 1:
            return others.pop()
    return Blocking.UNKNOWN


def _apply_incident(
    old: IncidentRecord | None, provider: Provider, incident: ProviderIncident, now: datetime
) -> tuple[IncidentRecord, AlertKind | None]:
    is_open = incident.resolved_at is None
    severity = incident.severity
    if severity is Severity.UNKNOWN and old is not None:
        severity = old.severity
    kind = None
    if old is None or not old.open:
        if is_open:
            kind = AlertKind.INCIDENT_OPENED
    elif not is_open:
        kind = AlertKind.INCIDENT_RESOLVED
    elif severity is not old.severity:
        kind = AlertKind.INCIDENT_SEVERITY_CHANGED
    new = IncidentRecord(
        provider=provider,
        incident_id=incident.id,
        severity=severity,
        open=is_open,
        listed=True,
        current=True,
        seen_at=now if old is None else old.seen_at,
    )
    return new, kind


def _touch[T: (SeriesRecord, AccountRecord, IncidentRecord)](
    old: T | None, new: T, now: datetime
) -> T:
    """`seen_at` só muda junto de outra mudança ou depois de 24 h, para poupar gravações."""
    if old is None or new != old or now - old.seen_at > _SEEN_REFRESH:
        return replace(new, seen_at=now)
    return new


def _available_events(records: tuple[AlertRecord, ...], now: datetime) -> list[EventRecord]:
    return [r for r in records if isinstance(r, EventRecord) and now - r.at <= EVENT_RETENTION]


def _event(kind: AlertKind, at: datetime, **subject) -> EventRecord:
    parts = [kind, at.isoformat()]
    parts += [
        subject.get(name)
        for name in ("harness", "account", "limit_group", "window", "provider", "incident_id")
    ]
    canonical = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    identifier = hashlib.sha256(canonical.encode("ascii")).hexdigest()
    return EventRecord(id=identifier, kind=kind, at=at, **subject)
