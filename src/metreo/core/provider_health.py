"""Saúde pública dos provedores, separada do coletor e do bloqueio por franquia (issue #14).

O registro guarda o resultado da consulta (`QueryResult`) à parte do estado do provedor
(`HealthState`): uma consulta que falha não apaga a última leitura válida, nem a torna
"operacional".
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from .snapshot import FailureReason, Harness
from .validation import (
    SnapshotContractError,
    require_instance,
    require_tuple,
    to_optional_utc,
    to_utc,
)

SCHEMA_VERSION = 1
MAX_INCIDENTS = 50
MAX_TITLE_LENGTH = 200
RESOLVED_RETENTION = timedelta(hours=24)
VALIDITY = timedelta(minutes=15)

_INCIDENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_REMOVED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


class Provider(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    OPENCODE = "opencode"
    GOOGLE = "google"


HARNESS_PROVIDER = {
    Harness.CLAUDE_CODE: Provider.ANTHROPIC,
    Harness.CODEX_CLI: Provider.OPENAI,
    Harness.OPENCODE_GO: Provider.OPENCODE,
    Harness.ANTIGRAVITY: Provider.GOOGLE,
}


class HealthState(StrEnum):
    """Do melhor para o pior; `unknown` fica fora da ordem."""

    OPERATIONAL = "operational"
    MAINTENANCE = "maintenance"
    DEGRADED = "degraded"
    PARTIAL_OUTAGE = "partial_outage"
    MAJOR_OUTAGE = "major_outage"
    UNKNOWN = "unknown"


_RANK = {state: rank for rank, state in enumerate(HealthState) if state != "unknown"}


class QueryResult(StrEnum):
    OK = "ok"
    FAILED = "failed"
    NO_SOURCE = "no_source"


class Severity(StrEnum):
    NONE = "none"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class Scope(StrEnum):
    """`PROVIDER`: a fonte não diz se o incidente afeta este harness."""

    COMPONENT = "component"
    PROVIDER = "provider"


def worst_state(states: Iterable[HealthState]) -> HealthState:
    """O pior estado. Um `unknown` só é encoberto por algo pior que `operational`."""
    states = tuple(states)
    known = [state for state in states if state is not HealthState.UNKNOWN]
    worst = max(known, key=_RANK.__getitem__, default=HealthState.UNKNOWN)
    if len(known) < len(states) and worst is HealthState.OPERATIONAL:
        return HealthState.UNKNOWN
    return worst


def valid_incident_id(value: object) -> bool:
    return isinstance(value, str) and _INCIDENT_ID.fullmatch(value) is not None


def clean_title(value: str | None) -> str | None:
    """Sem caracteres de controle nem de formatação, numa linha só e limitado."""
    if value is None:
        return None
    spaced = "".join(
        " " if unicodedata.category(char) in _REMOVED_CATEGORIES else char for char in value
    )
    return " ".join(spaced.split())[:MAX_TITLE_LENGTH].rstrip() or None


@dataclass(frozen=True, kw_only=True)
class ProviderIncident:
    id: str
    title: str | None
    severity: Severity
    scope: Scope
    started_at: datetime
    updated_at: datetime | None
    resolved_at: datetime | None
    link: str

    def __post_init__(self) -> None:
        if not valid_incident_id(self.id):
            raise SnapshotContractError("identificador inválido no campo 'id'")
        if self.title is not None and (
            not isinstance(self.title, str) or clean_title(self.title) != self.title
        ):
            raise SnapshotContractError("texto inválido no campo 'title'")
        require_instance(self.severity, Severity, "severity")
        require_instance(self.scope, Scope, "scope")
        object.__setattr__(self, "started_at", to_utc(self.started_at, "started_at"))
        for name in ("updated_at", "resolved_at"):
            object.__setattr__(self, name, to_optional_utc(getattr(self, name), name))
        if not isinstance(self.link, str) or not self.link.startswith("https://"):
            raise SnapshotContractError("endereço inválido no campo 'link'")


def select_incidents(
    incidents: Iterable[ProviderIncident], now: datetime
) -> tuple[ProviderIncident, ...]:
    """Abertos e resolvidos há 24 h ou menos; abertos primeiro, os mais recentes antes."""
    kept = [
        incident
        for incident in incidents
        if incident.resolved_at is None or now - incident.resolved_at <= RESOLVED_RETENTION
    ]
    kept.sort(key=lambda incident: incident.started_at, reverse=True)
    kept.sort(key=lambda incident: incident.resolved_at is not None)  # ordenação estável
    return tuple(kept[:MAX_INCIDENTS])


@dataclass(frozen=True, kw_only=True)
class ProviderHealth:
    provider: Provider
    result: QueryResult
    state: HealthState = HealthState.UNKNOWN
    incidents: tuple[ProviderIncident, ...] = ()
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    failure_reason: FailureReason | None = None

    def __post_init__(self) -> None:
        require_instance(self.provider, Provider, "provider")
        require_instance(self.result, QueryResult, "result")
        require_instance(self.state, HealthState, "state")
        incidents = require_tuple(self.incidents, ProviderIncident, "incidents")
        if len(incidents) > MAX_INCIDENTS:
            raise SnapshotContractError("itens demais no campo 'incidents'")
        object.__setattr__(self, "incidents", incidents)
        for name in ("last_attempt_at", "last_success_at"):
            object.__setattr__(self, name, to_optional_utc(getattr(self, name), name))
        if (self.result is QueryResult.FAILED) != (self.failure_reason is not None):
            raise SnapshotContractError("o campo 'failure_reason' só existe em uma falha")
        if self.failure_reason is not None:
            require_instance(self.failure_reason, FailureReason, "failure_reason")
        if self.result is QueryResult.OK and self.last_success_at is None:
            raise SnapshotContractError("falta o campo 'last_success_at'")


def no_source_health(provider: Provider) -> ProviderHealth:
    return ProviderHealth(provider=provider, result=QueryResult.NO_SOURCE)


def failed_health(
    provider: Provider,
    previous: ProviderHealth | None,
    reason: FailureReason,
    attempted_at: datetime,
) -> ProviderHealth:
    """Registra a falha e mantém o estado, os incidentes e o horário da última leitura."""
    base = previous or ProviderHealth(provider=provider, result=QueryResult.NO_SOURCE)
    return replace(
        base,
        result=QueryResult.FAILED,
        failure_reason=reason,
        last_attempt_at=attempted_at,
    )


def has_valid_reading(health: ProviderHealth | None, now: datetime) -> bool:
    """Há uma leitura válida de até 15 minutos, e não no futuro."""
    if health is None or health.last_success_at is None:
        return False
    return timedelta(0) <= now - health.last_success_at <= VALIDITY


def current_state(health: ProviderHealth | None, now: datetime) -> HealthState:
    """O estado gravado, enquanto a última leitura válida tiver até 15 minutos."""
    return health.state if has_valid_reading(health, now) else HealthState.UNKNOWN


# --- Forma serializada -------------------------------------------------------------------

_INCIDENT_KEYS = frozenset(
    {"id", "title", "severity", "scope", "started_at", "updated_at", "resolved_at", "link"}
)
_HEALTH_KEYS = frozenset(
    {
        "schema_version",
        "provider",
        "result",
        "state",
        "incidents",
        "last_attempt_at",
        "last_success_at",
        "failure_reason",
    }
)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _moment(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def to_dict(health: ProviderHealth) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "provider": health.provider.value,
        "result": health.result.value,
        "state": health.state.value,
        "incidents": [
            {
                "id": incident.id,
                "title": incident.title,
                "severity": incident.severity.value,
                "scope": incident.scope.value,
                "started_at": _iso(incident.started_at),
                "updated_at": _iso(incident.updated_at),
                "resolved_at": _iso(incident.resolved_at),
                "link": incident.link,
            }
            for incident in health.incidents
        ],
        "last_attempt_at": _iso(health.last_attempt_at),
        "last_success_at": _iso(health.last_success_at),
        "failure_reason": None if health.failure_reason is None else health.failure_reason.value,
    }


def _require_keys(data: object, keys: frozenset[str]) -> Mapping:
    if not isinstance(data, Mapping) or set(data) != keys:
        raise SnapshotContractError("campos inesperados na saúde do provedor")
    return data


def from_dict(data: object) -> ProviderHealth:
    """Leitura estrita: levanta `ValueError` ou `TypeError` sem repetir o que leu."""
    data = _require_keys(data, _HEALTH_KEYS)
    version = data["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        raise SnapshotContractError("versão desconhecida da saúde do provedor")
    if not isinstance(data["incidents"], list):
        raise SnapshotContractError("o campo 'incidents' deve ser uma sequência")
    incidents = []
    for item in data["incidents"]:
        item = _require_keys(item, _INCIDENT_KEYS)
        incidents.append(
            ProviderIncident(
                id=item["id"],
                title=item["title"],
                severity=Severity(item["severity"]),
                scope=Scope(item["scope"]),
                started_at=_moment(item["started_at"]),
                updated_at=_moment(item["updated_at"]),
                resolved_at=_moment(item["resolved_at"]),
                link=item["link"],
            )
        )
    reason = data["failure_reason"]
    return ProviderHealth(
        provider=Provider(data["provider"]),
        result=QueryResult(data["result"]),
        state=HealthState(data["state"]),
        incidents=tuple(incidents),
        last_attempt_at=_moment(data["last_attempt_at"]),
        last_success_at=_moment(data["last_success_at"]),
        failure_reason=None if reason is None else FailureReason(reason),
    )
