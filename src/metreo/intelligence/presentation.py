"""Textos do ICS, dos incidentes e das coincidências, comuns ao `status` e à TUI.

Cada linha é uma lista de pedaços, sem separador nem símbolo: cada interface põe os seus.
"""

from dataclasses import dataclass
from datetime import datetime

from metreo.core.presentation import FAILURE_TEXTS, format_decimal, format_local, health_texts
from metreo.core.provider_health import (
    HARNESS_PROVIDER,
    HealthState,
    ProviderHealth,
    ProviderIncident,
    Scope,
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
