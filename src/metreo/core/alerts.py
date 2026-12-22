"""Contrato do motor de alertas (F8, issue #16): registros, visão e serialização estrita.

Os registros guardam só identidades pseudonimizadas. As identidades originais, o título e o
link de um incidente entram apenas na visão, a partir dos snapshots e da saúde atuais.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from enum import StrEnum

from .provider_health import Provider, ProviderIncident, Severity, valid_incident_id
from .snapshot import Harness, QuotaIdentity, WindowKind
from .validation import require_instance, to_utc

EVENT_RETENTION = timedelta(hours=24)


class AlertKind(StrEnum):
    QUOTA_CRITICAL = "quota_critical"
    BLOCKED = "blocked"
    INCIDENT_OPENED = "incident_opened"
    INCIDENT_SEVERITY_CHANGED = "incident_severity_changed"
    INCIDENT_RESOLVED = "incident_resolved"
    WINDOW_RENEWED = "window_renewed"
    PACE_DEFICIT = "pace_deficit"


INCIDENT_KINDS = frozenset(
    {AlertKind.INCIDENT_OPENED, AlertKind.INCIDENT_SEVERITY_CHANGED, AlertKind.INCIDENT_RESOLVED}
)


class AlertError(StrEnum):
    KEY_UNAVAILABLE = "key_unavailable"
    CORRUPT_STATE = "corrupt_state"
    LOCK_TIMEOUT = "lock_timeout"
    STORAGE_LIMIT = "storage_limit"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, kw_only=True)
class SeriesRecord:
    """Condições de uma série de franquia.

    `cycle` conta as renovações confirmadas. O déficit de ritmo está ativo, e já gerou o seu
    evento, quando `pace_cycle == cycle`: assim uma renovação o rearma mesmo sem limiar, sem
    tocar no que o ritmo guardou.
    """

    harness: Harness
    account: str | None
    limit_group: str
    window: str
    window_kind: WindowKind
    resets_at: datetime | None
    seen_at: datetime
    cycle: int = 0
    critical_active: bool = False
    critical_fired: bool = False
    pace_cycle: int | None = None
    current: bool = False
    pace_current: bool = False
    # A fonte deixou de informar o horário: o guardado venceu e uma leitura posterior veio
    # sem outro. A série continua visível.
    reset_missing: bool = False

    @property
    def key(self) -> tuple:
        return (self.harness, self.account, self.limit_group, self.window)


@dataclass(frozen=True, kw_only=True)
class AccountRecord:
    """Última situação de bloqueio conhecida de uma conta de um harness."""

    harness: Harness
    account: str | None
    blocked: bool
    current: bool
    seen_at: datetime

    @property
    def key(self) -> tuple:
        return (self.harness, self.account)


@dataclass(frozen=True, kw_only=True)
class IncidentRecord:
    """`listed`: o incidente estava na última leitura válida do provedor."""

    provider: Provider
    incident_id: str
    severity: Severity
    open: bool
    listed: bool
    current: bool
    seen_at: datetime

    @property
    def key(self) -> tuple:
        return (self.provider, self.incident_id)


@dataclass(frozen=True, kw_only=True)
class EventRecord:
    id: str
    kind: AlertKind
    at: datetime
    harness: Harness | None = None
    account: str | None = None
    limit_group: str | None = None
    window: str | None = None
    provider: Provider | None = None
    incident_id: str | None = None
    severity: Severity | None = None

    @property
    def key(self) -> tuple:
        return (self.id,)


@dataclass(frozen=True, kw_only=True)
class PaceSetting:
    """Existe só quando a última avaliação das franquias recebeu um limiar de déficit."""

    enabled: bool = True

    @property
    def key(self) -> tuple:
        return ()


type AlertRecord = SeriesRecord | AccountRecord | IncidentRecord | EventRecord | PaceSetting


@dataclass(frozen=True, kw_only=True)
class ActiveAlert:
    """Condição em vigor. `current` é falso quando os dados atuais não permitem confirmá-la.

    No bloqueio, `identity` é a de uma das séries atuais da conta.
    """

    kind: AlertKind
    current: bool
    harness: Harness | None = None
    window: str | None = None
    identity: QuotaIdentity | None = None
    provider: Provider | None = None
    incident_id: str | None = None
    severity: Severity | None = None
    incident: ProviderIncident | None = None


@dataclass(frozen=True, kw_only=True)
class AlertEvent:
    id: str
    kind: AlertKind
    at: datetime
    harness: Harness | None = None
    window: str | None = None
    identity: QuotaIdentity | None = None
    provider: Provider | None = None
    incident_id: str | None = None
    severity: Severity | None = None
    incident: ProviderIncident | None = None


@dataclass(frozen=True)
class AlertView:
    active: tuple[ActiveAlert, ...] = ()
    events: tuple[AlertEvent, ...] = ()
    quota_error: AlertError | None = None
    incident_error: AlertError | None = None


def build_view(
    records: Iterable[AlertRecord],
    now: datetime,
    *,
    series: Mapping[tuple, QuotaIdentity] | None = None,
    accounts: Mapping[tuple, QuotaIdentity] | None = None,
    disabled: frozenset[Harness] = frozenset(),
    incidents: Mapping[tuple, ProviderIncident] | None = None,
) -> tuple[tuple[ActiveAlert, ...], tuple[AlertEvent, ...]]:
    """Alertas ativos e eventos dos registros, com os dados atuais indexados por `key`."""
    now = to_utc(now, "now")
    # Ordem estável: a da avaliação e a do arquivo diferem.
    records = sorted(records, key=lambda record: (type(record).__name__, str(record.key)))
    series, accounts, incidents = series or {}, accounts or {}, incidents or {}
    pace = any(isinstance(record, PaceSetting) for record in records)
    active: list[ActiveAlert] = []
    events: list[AlertEvent] = []

    for record in records:
        match record:
            case SeriesRecord() if record.harness not in disabled:
                expired = record.resets_at is not None and record.resets_at <= now
                if expired and not record.reset_missing:
                    continue
                common = {
                    "harness": record.harness,
                    "window": record.window,
                    "identity": series.get(record.key),
                }
                if record.critical_active:
                    active.append(
                        ActiveAlert(kind=AlertKind.QUOTA_CRITICAL, current=record.current, **common)
                    )
                if pace and record.pace_cycle == record.cycle:
                    active.append(
                        ActiveAlert(
                            kind=AlertKind.PACE_DEFICIT, current=record.pace_current, **common
                        )
                    )
            case AccountRecord() if record.blocked and record.harness not in disabled:
                active.append(
                    ActiveAlert(
                        kind=AlertKind.BLOCKED,
                        current=record.current,
                        harness=record.harness,
                        identity=accounts.get(record.key),
                    )
                )
            case IncidentRecord() if record.open and record.listed:
                active.append(
                    ActiveAlert(
                        kind=AlertKind.INCIDENT_OPENED,
                        current=record.current,
                        provider=record.provider,
                        incident_id=record.incident_id,
                        severity=record.severity,
                        incident=incidents.get(record.key),
                    )
                )
            case EventRecord() if now - record.at <= EVENT_RETENTION:
                if record.kind is AlertKind.BLOCKED:
                    identity = accounts.get((record.harness, record.account))
                else:
                    identity = series.get(
                        (record.harness, record.account, record.limit_group, record.window)
                    )
                events.append(
                    AlertEvent(
                        id=record.id,
                        kind=record.kind,
                        at=record.at,
                        harness=record.harness,
                        window=record.window,
                        identity=identity,
                        provider=record.provider,
                        incident_id=record.incident_id,
                        severity=record.severity,
                        incident=incidents.get((record.provider, record.incident_id)),
                    )
                )

    events.sort(key=lambda event: (event.at, event.id))
    return tuple(active), tuple(events)


# --- Forma serializada -------------------------------------------------------------------

_HEX = re.compile(r"[0-9a-f]{64}")
_WINDOW = re.compile(r"[a-z0-9]{1,16}")


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("registro de alerta inválido")


def _flag(value: object) -> bool:
    _check(type(value) is bool)
    return value


def _count(value: object) -> int:
    _check(type(value) is int and value >= 0)
    return value


def _digest(value: object) -> str:
    _check(isinstance(value, str) and _HEX.fullmatch(value) is not None)
    return value


def _window(value: object) -> str:
    _check(isinstance(value, str) and _WINDOW.fullmatch(value) is not None)
    return value


def _incident_id(value: object) -> str:
    _check(valid_incident_id(value))
    return value


def _moment(value: object) -> datetime:
    return to_utc(datetime.fromisoformat(require_instance(value, str, "at")), "at")


def _optional(decode: Callable) -> Callable:
    return lambda value: None if value is None else decode(value)


_DECODERS: dict[str, tuple[type, dict[str, Callable]]] = {
    "series": (
        SeriesRecord,
        {
            "harness": Harness,
            "account": _optional(_digest),
            "limit_group": _digest,
            "window": _window,
            "window_kind": WindowKind,
            "resets_at": _optional(_moment),
            "seen_at": _moment,
            "cycle": _count,
            "critical_active": _flag,
            "critical_fired": _flag,
            "pace_cycle": _optional(_count),
            "current": _flag,
            "pace_current": _flag,
            "reset_missing": _flag,
        },
    ),
    "account": (
        AccountRecord,
        {
            "harness": Harness,
            "account": _optional(_digest),
            "blocked": _flag,
            "current": _flag,
            "seen_at": _moment,
        },
    ),
    "incident": (
        IncidentRecord,
        {
            "provider": Provider,
            "incident_id": _incident_id,
            "severity": Severity,
            "open": _flag,
            "listed": _flag,
            "current": _flag,
            "seen_at": _moment,
        },
    ),
    "event": (
        EventRecord,
        {
            "id": _digest,
            "kind": AlertKind,
            "at": _moment,
            "harness": _optional(Harness),
            "account": _optional(_digest),
            "limit_group": _optional(_digest),
            "window": _optional(_window),
            "provider": _optional(Provider),
            "incident_id": _optional(_incident_id),
            "severity": _optional(Severity),
        },
    ),
    "pace": (PaceSetting, {"enabled": _flag}),
}

_TYPE_NAMES = {cls: name for name, (cls, _) in _DECODERS.items()}


def to_entry(record: AlertRecord) -> dict:
    entry = {"type": _TYPE_NAMES[type(record)]}
    for field in fields(record):
        value = getattr(record, field.name)
        entry[field.name] = value.isoformat() if isinstance(value, datetime) else value
    return entry


def from_entry(entry: object) -> AlertRecord:
    """Leitura estrita: levanta `ValueError` ou `TypeError` sem repetir o que leu."""
    _check(isinstance(entry, dict) and isinstance(entry.get("type"), str))
    _check(entry["type"] in _DECODERS)
    cls, decoders = _DECODERS[entry["type"]]
    _check(set(entry) == {"type", *decoders})
    record = cls(**{name: decode(entry[name]) for name, decode in decoders.items()})
    if isinstance(record, EventRecord):
        if record.kind in INCIDENT_KINDS:
            _check(record.provider is not None and record.incident_id is not None)
        else:
            _check(record.harness is not None)
    return record
