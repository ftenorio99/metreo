"""Consulta passiva das páginas de status oficiais dos provedores (issue #14).

Sem credencial, chave ou dado local. O Google (Antigravity) não tem fonte oficial para o
produto e fica fora de `SOURCES`. Nenhum link é copiado da resposta, e nenhum texto dela,
além do título saneado dos incidentes, chega ao registro.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from metreo.core.drift import Field, ListOf, Node, Obj, Scalar, check_shape
from metreo.core.provider_health import (
    HealthState,
    Provider,
    ProviderHealth,
    ProviderIncident,
    QueryResult,
    Scope,
    Severity,
    clean_title,
    select_incidents,
    valid_incident_id,
    worst_state,
)
from metreo.core.snapshot import FailureReason

from . import http_json

SOCKET_TIMEOUT = 5.0
TOTAL_TIMEOUT = 10.0
OPENCODE_STALE_AFTER = timedelta(minutes=3)


class ProviderStatusFailure(Exception):
    """Falha da consulta, com motivo fixo do METREO e nenhum texto da fonte."""

    def __init__(self, reason: FailureReason, rate_limited: bool = False) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.rate_limited = rate_limited


type Reading = tuple[HealthState, list[ProviderIncident]]


@dataclass(frozen=True)
class Source:
    """A fonte de um provedor: URLs, componentes do harness, página oficial e conversão."""

    provider: Provider
    urls: tuple[str, ...]
    components: tuple[str, ...]
    page: str
    convert: Callable[..., Reading]


# --- Comum aos dois formatos -------------------------------------------------------------

_STRING = Scalar("string")
_OPTIONAL_STRING = Scalar("string", nullable=True)


def _check(body: object, shape: Node) -> None:
    if any(finding.category.is_breaking for finding in check_shape(body, shape)):
        raise ProviderStatusFailure(FailureReason.SCHEMA_DRIFT)


def _check_ids(incidents: list) -> None:
    if not all(valid_incident_id(incident["id"]) for incident in incidents):
        raise ProviderStatusFailure(FailureReason.INVALID_RESPONSE)


def _state(
    statuses: Mapping[str, str], source: Source, known: Mapping[str, HealthState]
) -> HealthState:
    if not all(component in statuses for component in source.components):
        raise ProviderStatusFailure(FailureReason.SCHEMA_DRIFT)
    return worst_state(
        known.get(statuses[component], HealthState.UNKNOWN) for component in source.components
    )


def _scope(declared: list[str], source: Source) -> Scope | None:
    """`None` descarta o incidente: ele declara só componentes de outros produtos."""
    if not declared:
        return Scope.PROVIDER
    if any(component in source.components for component in declared):
        return Scope.COMPONENT
    return None


# --- Statuspage (Anthropic e OpenAI) -----------------------------------------------------

_STATUSPAGE_STATES = {
    "operational": HealthState.OPERATIONAL,
    "degraded_performance": HealthState.DEGRADED,
    "partial_outage": HealthState.PARTIAL_OUTAGE,
    "major_outage": HealthState.MAJOR_OUTAGE,
    "under_maintenance": HealthState.MAINTENANCE,
}
_STATUSPAGE_SEVERITIES = {
    "none": Severity.NONE,
    "minor": Severity.MINOR,
    "major": Severity.MAJOR,
    "critical": Severity.CRITICAL,
}
_SUMMARY = Obj({"components": Field(ListOf(Obj({"id": Field(_STRING), "status": Field(_STRING)})))})
_INCIDENTS = Obj(
    {
        "incidents": Field(
            ListOf(
                Obj(
                    {
                        "id": Field(_STRING),
                        "name": Field(_OPTIONAL_STRING),
                        "status": Field(_STRING),
                        "impact": Field(_STRING),
                        "created_at": Field(_STRING),
                        "updated_at": Field(_STRING),
                        "started_at": Field(_OPTIONAL_STRING, required=False),
                        "resolved_at": Field(_OPTIONAL_STRING, required=False),
                        "components": Field(
                            ListOf(Obj({"id": Field(_STRING)}), nullable=True), required=False
                        ),
                    }
                )
            )
        )
    }
)


def _iso(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(UTC)
    except OverflowError, ValueError:
        pass
    raise ProviderStatusFailure(FailureReason.SCHEMA_DRIFT)


def convert_statuspage(bodies: tuple[dict, ...], source: Source, received_at: datetime) -> Reading:
    """`summary.json` dá os componentes; `incidents.json`, os incidentes."""
    summary, listing = bodies
    _check(summary, _SUMMARY)
    _check(listing, _INCIDENTS)
    _check_ids(listing["incidents"])

    statuses = {item["id"]: item["status"] for item in summary["components"]}
    state = _state(statuses, source, _STATUSPAGE_STATES)

    incidents = []
    for item in listing["incidents"]:
        started_at = _iso(item.get("started_at")) or _iso(item["created_at"])
        updated_at = _iso(item["updated_at"])
        resolved_at = _iso(item.get("resolved_at"))
        if resolved_at is None and item["status"] in ("resolved", "postmortem"):
            resolved_at = updated_at
        scope = _scope([part["id"] for part in item.get("components") or []], source)
        if scope is None:
            continue
        incidents.append(
            ProviderIncident(
                id=item["id"],
                title=clean_title(item["name"]),
                severity=_STATUSPAGE_SEVERITIES.get(item["impact"], Severity.UNKNOWN),
                scope=scope,
                started_at=started_at,
                updated_at=updated_at,
                resolved_at=resolved_at,
                link=f"{source.page}/incidents/{item['id']}",
            )
        )
    return state, incidents


# --- OpenCode ----------------------------------------------------------------------------

_OPENCODE_STATES = {
    "operational": HealthState.OPERATIONAL,
    "degraded": HealthState.DEGRADED,
    "outage": HealthState.MAJOR_OUTAGE,
}
_OPENCODE_SEVERITIES = {"degraded": Severity.MINOR, "outage": Severity.MAJOR}
_NUMBER = Scalar("number")
_OPENCODE = Obj(
    {
        "updatedAt": Field(_NUMBER),
        "stale": Field(Scalar("boolean")),
        "components": Field(ListOf(Obj({"service": Field(_STRING), "status": Field(_STRING)}))),
        "incidents": Field(
            ListOf(
                Obj(
                    {
                        "id": Field(_STRING),
                        "service": Field(_OPTIONAL_STRING, required=False),
                        "status": Field(_STRING),
                        "startedAt": Field(_NUMBER),
                        "resolvedAt": Field(Scalar("number", nullable=True), required=False),
                    }
                )
            )
        ),
    }
)


def _epoch_ms(value: float | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=value)
    except OverflowError, ValueError:
        pass
    raise ProviderStatusFailure(FailureReason.SCHEMA_DRIFT)


def convert_opencode(bodies: tuple[dict, ...], source: Source, received_at: datetime) -> Reading:
    """Uma página parada (`stale` ou com 3 minutos ou mais) não informa estado nenhum."""
    (body,) = bodies
    _check(body, _OPENCODE)
    _check_ids(body["incidents"])

    statuses = {item["service"]: item["status"] for item in body["components"]}
    state = _state(statuses, source, _OPENCODE_STATES)
    if body["stale"] or received_at - _epoch_ms(body["updatedAt"]) >= OPENCODE_STALE_AFTER:
        state = HealthState.UNKNOWN

    incidents = []
    for item in body["incidents"]:
        started_at = _epoch_ms(item["startedAt"])
        resolved_at = _epoch_ms(item.get("resolvedAt"))
        service = item.get("service")
        scope = _scope([service] if service else [], source)
        if scope is None:
            continue
        incidents.append(
            ProviderIncident(
                id=item["id"],
                title=None,
                severity=_OPENCODE_SEVERITIES.get(item["status"], Severity.UNKNOWN),
                scope=scope,
                started_at=started_at,
                updated_at=None,
                resolved_at=resolved_at,
                link=source.page,
            )
        )
    return state, incidents


# --- Fontes e consulta -------------------------------------------------------------------


def _statuspage(provider: Provider, page: str, components: tuple[str, ...]) -> Source:
    urls = (f"{page}/api/v2/summary.json", f"{page}/api/v2/incidents.json")
    return Source(provider, urls, components, page, convert_statuspage)


SOURCES: Mapping[Provider, Source] = {
    Provider.ANTHROPIC: _statuspage(
        Provider.ANTHROPIC,
        "https://status.claude.com",
        ("yyzkbfz2thpt", "k8w3r06qmzrp"),  # Claude Code e Claude API
    ),
    Provider.OPENAI: _statuspage(
        Provider.OPENAI,
        "https://status.openai.com",
        ("01KMKFAMWKNQ84Z1766MV08ZDE", "01KMP3KP5MGE23B80K1EK4S8PV"),  # CLI e Codex API
    ),
    Provider.OPENCODE: Source(
        Provider.OPENCODE,
        ("https://status.opencode.ai/api/status",),
        ("go", "inference"),
        "https://status.opencode.ai",
        convert_opencode,
    ),
}


def fetch_health(
    source: Source,
    *,
    attempted_at: datetime,
    now: Callable[[], datetime] = http_json.utcnow,
    socket_timeout: float = SOCKET_TIMEOUT,
    total_timeout: float = TOTAL_TIMEOUT,
    monotonic: Callable[[], float] = time.monotonic,
) -> ProviderHealth:
    """Faz todas as requisições da fonte; se uma falha, a consulta inteira falha."""
    bodies = []
    failure: ProviderStatusFailure | None = None
    try:
        for url in source.urls:
            body, received_at = http_json.get_json(
                url,
                socket_timeout=socket_timeout,
                total_timeout=total_timeout,
                monotonic=monotonic,
                now=now,
            )
            bodies.append(body)
    except http_json.HttpJsonFailure as error:
        failure = ProviderStatusFailure(error.reason, error.status == 429)
    if failure is not None:
        raise failure

    state, incidents = source.convert(tuple(bodies), source, received_at)
    return ProviderHealth(
        provider=source.provider,
        result=QueryResult.OK,
        state=state,
        incidents=select_incidents(incidents, received_at),
        last_attempt_at=attempted_at,
        last_success_at=received_at,
    )
