"""Textos do ICS, dos incidentes, das coincidências e dos alertas, comuns à CLI e à TUI.

Cada linha é uma lista de pedaços, sem separador nem símbolo: cada interface põe os seus.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from metreo.core.alerts import INCIDENT_KINDS, ActiveAlert, AlertError, AlertEvent, AlertKind
from metreo.core.presentation import (
    FAILURE_TEXTS,
    HARNESS_NAMES,
    PROVIDER_NAMES,
    format_decimal,
    format_local,
    health_texts,
)
from metreo.core.provider_health import (
    HARNESS_PROVIDER,
    HealthState,
    ProviderHealth,
    ProviderIncident,
    Scope,
    Severity,
    current_state,
)
from metreo.core.snapshot import CollectorSnapshot, Harness

from .coincidence import Coincidence, SignalKind, find_coincidences, shown_incidents
from .sustainable_index import IndexUnavailableReason, PaceCondition, RateUnit, SustainableIndex

UNIT_TEXTS = {RateUnit.PERCENT_PER_HOUR: "%/h", RateUnit.PERCENT_PER_DAY: "%/dia"}
CONDITION_TEXTS = {
    PaceCondition.SURPLUS: "folga",
    PaceCondition.BALANCED: "equilíbrio",
    PaceCondition.CONTENTION: "contenção",
}
UNAVAILABLE_TEXTS = {
    IndexUnavailableReason.UNSUPPORTED_WINDOW: "janela móvel ou desconhecida",
    IndexUnavailableReason.UNKNOWN_DURATION: "duração da janela desconhecida",
    IndexUnavailableReason.NO_VALID_READING: "sem leitura válida",
    IndexUnavailableReason.UNKNOWN_RESET: "renovação desconhecida",
    IndexUnavailableReason.EXPIRED_RESET: "renovação já passou",
    IndexUnavailableReason.STALE_READING: "leitura antiga",
    IndexUnavailableReason.INCOMPATIBLE_RESET: "renovação além da duração",
}


def _positive(value: float) -> str:
    """Um valor acima de 0 nunca sai como `0,0`."""
    text = format_decimal(value)
    return "<0,1" if value > 0 and text == "0,0" else text


def _difference(margin: float) -> str:
    text = format_decimal(abs(margin))
    if text == "0,0":
        return text
    return ("+" if margin > 0 else "-") + text


def index_pieces(index: SustainableIndex) -> list[str]:
    """`ICS`, saldo ideal e condição; sem cálculo, `ICS indisponível` e o motivo."""
    if index.unavailable_reason is not None:
        return ["ICS indisponível", UNAVAILABLE_TEXTS[index.unavailable_reason]]
    return [
        f"ICS {_positive(index.sustainable_rate)} {UNIT_TEXTS[index.unit]}",
        f"saldo ideal {_positive(index.ideal_balance)}%",
        f"{CONDITION_TEXTS[index.condition]} {_difference(index.margin)} pp",
    ]


def incident_pieces(incident: ProviderIncident) -> list[str]:
    pieces = [
        f"incidente: {incident.title or 'sem título'}",
        f"início {format_local(incident.started_at)}",
    ]
    if incident.resolved_at is not None:
        pieces.append(f"resolvido {format_local(incident.resolved_at)}")
    if incident.scope is Scope.PROVIDER:
        pieces.append("a fonte não diz se afeta este harness")
    pieces.append(incident.link)
    return pieces


def coincidence_pieces(coincidence: Coincidence) -> list[str]:
    if coincidence.signal is SignalKind.COLLECTION_FAILURE:
        signal = f"falha na coleta ({FAILURE_TEXTS[coincidence.failure_reason]})"
    else:
        window = coincidence.window
        if coincidence.limit_group != "default":
            window = f"{coincidence.limit_group} {window}"
        signal = f"bloqueio na janela {window}"
    latest, *others = coincidence.incidents
    title = f"incidente: {latest.title or 'sem título'}"
    if others:
        title += f" e mais {len(others)}"
    return [
        "coincidência temporal",
        signal,
        f"em {format_local(coincidence.at)}",
        title,
        "não indica causa",
    ]


@dataclass(frozen=True)
class ProviderEntry:
    """Uma informação do bloco do provedor: `state`, `incident`, `more` ou `coincidence`."""

    kind: str
    pieces: list[str]
    state: HealthState | None = None


def provider_entries(
    harness: Harness,
    snapshot: CollectorSnapshot | None,
    health: ProviderHealth | None,
    error: str | None,
    page: str | None,
    now: datetime,
) -> list[ProviderEntry]:
    """O bloco do provedor de um harness, na ordem em que é exibido."""
    state = current_state(health, now)
    texts = health_texts(HARNESS_PROVIDER[harness], health, error, now)
    if page is not None and state not in (HealthState.OPERATIONAL, HealthState.UNKNOWN):
        texts.append(f"página oficial: {page}")
    entries = [ProviderEntry("state", texts, state)]
    coincidences = find_coincidences(snapshot, health, now)
    incidents, hidden = shown_incidents(health, coincidences, now)
    entries.extend(ProviderEntry("incident", incident_pieces(item)) for item in incidents)
    if hidden:
        noun = "incidente" if hidden == 1 else "incidentes"
        entries.append(ProviderEntry("more", [f"e mais {hidden} {noun}"]))
    entries.extend(ProviderEntry("coincidence", coincidence_pieces(c)) for c in coincidences)
    return entries


# --- Alertas (issue #17) -----------------------------------------------------------------

NOT_CONFIRMED = "não confirmado pela leitura atual"
NO_ACTIVE_ALERTS = "nenhum alerta ativo"
NO_EVENTS = "nenhum evento nas últimas 24 h"
EVENTS_INCOMPLETE = "os eventos podem estar incompletos"
QUOTA_UNAVAILABLE = "alertas de franquia indisponíveis"
INCIDENTS_UNAVAILABLE = "alertas de incidente indisponíveis"
PACE_UNAVAILABLE = "limiar de ritmo indisponível"
INVALID_DEFICIT = "o limiar deve ser um número maior que 1 e no máximo 100 (ex.: 1.5)"
ALERT_TEXTS = {
    AlertKind.BLOCKED: "bloqueio",
    AlertKind.QUOTA_CRITICAL: "franquia crítica",
    AlertKind.INCIDENT_OPENED: "incidente",
    AlertKind.PACE_DEFICIT: "déficit de ritmo",
}
ALERT_SYMBOLS = {
    AlertKind.BLOCKED: "■",
    AlertKind.QUOTA_CRITICAL: "✖",
    AlertKind.INCIDENT_OPENED: "◆",
    AlertKind.INCIDENT_SEVERITY_CHANGED: "◇",
    AlertKind.INCIDENT_RESOLVED: "✓",
    AlertKind.WINDOW_RENEWED: "●",
    AlertKind.PACE_DEFICIT: "▼",
}
EVENT_TEXTS = ALERT_TEXTS | {
    AlertKind.INCIDENT_OPENED: "incidente aberto",
    AlertKind.INCIDENT_SEVERITY_CHANGED: "incidente mudou de severidade",
    AlertKind.INCIDENT_RESOLVED: "incidente resolvido",
    AlertKind.WINDOW_RENEWED: "janela renovada",
}
SEVERITY_TEXTS = {
    Severity.CRITICAL: "severidade crítica",
    Severity.MAJOR: "severidade alta",
    Severity.MINOR: "severidade baixa",
    Severity.NONE: "sem impacto",
    Severity.UNKNOWN: "severidade desconhecida",
}
# As chaves incluem os valores de `ReadError`, usados no erro do limiar.
ALERT_ERROR_TEXTS = {
    AlertError.KEY_UNAVAILABLE: "chave indisponível no cofre de segredos",
    AlertError.CORRUPT_STATE: "arquivo corrompido ou de outra versão",
    AlertError.LOCK_TIMEOUT: "estado ocupado por outro processo",
    AlertError.STORAGE_LIMIT: "limite de armazenamento atingido",
    AlertError.UNREADABLE: "sem acesso ao estado",
}
_ALERT_ORDER = tuple(ALERT_TEXTS)
_SEVERITY_ORDER = tuple(SEVERITY_TEXTS)


def alert_error_texts(
    quota_error: str | None, incident_error: str | None, pace_error: str | None
) -> list[str]:
    """`domínio: motivo` de cada leitura de alertas que falhou, sem símbolo."""
    errors = (
        (QUOTA_UNAVAILABLE, quota_error),
        (INCIDENTS_UNAVAILABLE, incident_error),
        (PACE_UNAVAILABLE, pace_error),
    )
    return [f"{domain}: {ALERT_ERROR_TEXTS[error]}" for domain, error in errors if error]


def pace_status_text(threshold: float | None) -> str:
    """A situação do alerta de ritmo, com vírgula decimal."""
    if threshold is None:
        return "alerta de ritmo: desligado"
    value = str(threshold).removesuffix(".0").replace(".", ",")
    return f"alerta de ritmo: ligado, com déficit a partir de {value} pp"


def ordered_alerts(active: Iterable[ActiveAlert]) -> list[ActiveAlert]:
    """Bloqueio, franquia crítica, incidente (da maior para a menor severidade) e ritmo."""

    def rank(alert: ActiveAlert) -> tuple[int, int]:
        severity = 0 if alert.severity is None else _SEVERITY_ORDER.index(alert.severity)
        return _ALERT_ORDER.index(alert.kind), severity

    return sorted(active, key=rank)


def _subject_pieces(item: ActiveAlert | AlertEvent) -> list[str]:
    """Harness e janela, ou provedor, severidade e título. Nunca a conta."""
    if item.kind in INCIDENT_KINDS:
        title = (
            f"id {item.incident_id}"
            if item.incident is None
            else item.incident.title or "sem título"
        )
        return [PROVIDER_NAMES[item.provider], SEVERITY_TEXTS[item.severity], title]
    pieces = [HARNESS_NAMES[item.harness]]
    if item.window is not None:
        group = None if item.identity is None else item.identity.limit_group
        window = item.window if group in (None, "default") else f"{group} {item.window}"
        pieces.append(f"janela {window}")
    return pieces


def alert_pieces(alert: ActiveAlert) -> list[str]:
    pieces = [ALERT_TEXTS[alert.kind], *_subject_pieces(alert)]
    if not alert.current:
        pieces.append(NOT_CONFIRMED)
    return pieces


def event_pieces(event: AlertEvent) -> list[str]:
    return [EVENT_TEXTS[event.kind], *_subject_pieces(event), f"em {format_local(event.at)}"]


def notification_texts(event: AlertEvent) -> tuple[str, str]:
    """Título e corpo da notificação (issue #68), só com textos canônicos.

    Ficam de fora a conta, o grupo de limite e o título, o id e o link do incidente.
    """
    title = EVENT_TEXTS[event.kind]
    if event.kind in INCIDENT_KINDS:
        pieces = [PROVIDER_NAMES[event.provider], SEVERITY_TEXTS[event.severity]]
    else:
        pieces = [HARNESS_NAMES[event.harness]]
        if event.window is not None:
            pieces.append(f"janela {event.window}")
    pieces.append(f"em {format_local(event.at)}")
    return title[:1].upper() + title[1:], " · ".join(pieces)
