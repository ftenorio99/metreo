"""Comando `metreo status`: exibe o estado compartilhado sem coletar (issue #10).

Só lê: não inicia subprocesso, não acessa a rede, não obtém trava nem grava nada.
"""

import json
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from metreo.collectors import opencode_go
from metreo.collectors.provider_status import SOURCES
from metreo.core.bottleneck import has_renewed, most_restrictive
from metreo.core.presentation import (
    EMPTY_MARKS,
    FIRST_READ_COMMANDS,
    HARNESS_NAMES,
    NEVER_COLLECTED,
    READ_ERROR_TEXTS,
    SHORT_NAMES,
    STATE_TEXTS,
    format_duration,
    format_local,
    format_percent,
    metric_marks,
    window_label,
)
from metreo.core.provider_health import HARNESS_PROVIDER, Provider, current_state
from metreo.core.provider_health import to_dict as health_to_dict
from metreo.core.serialization import to_display_dict
from metreo.core.snapshot import CollectorSnapshot, CollectorStatus, Harness, QuotaMetric
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.coincidence import find_coincidences
from metreo.intelligence.presentation import index_pieces, provider_entries
from metreo.intelligence.sustainable_index import SustainableIndex, evaluate_sustainable_index
from metreo.storage import cooldown, files
from metreo.storage.provider_health import HealthRead
from metreo.storage.provider_health import directory as provider_directory
from metreo.storage.provider_health import read_all as read_health
from metreo.storage.snapshots import ReadError, SnapshotRead, read_all

FORMAT_VERSION = 1

Reads = Mapping[Harness, SnapshotRead]
Health = Mapping[Provider, HealthRead]
# Fim do cooldown em curso de cada destino; quem não está em cooldown fica de fora.
Cooldowns = Mapping[Harness | Provider, datetime]


def _compact_text(read: SnapshotRead, now: datetime, countdown: bool) -> str:
    if read.error is not None:
        return "erro de leitura"
    snapshot = read.snapshot
    if snapshot is None:
        return "sem leitura"
    if snapshot.status is CollectorStatus.DISABLED:
        return "desabilitado"
    metric = most_restrictive(snapshot.metrics, now)
    if metric is None:
        return EMPTY_MARKS.get(snapshot.status, "sem leitura")
    parts = [format_percent(metric.remaining_percent, metric.precision), metric.identity.window]
    resets_at = metric.identity.resets_at
    if countdown and resets_at is not None and resets_at > now:
        parts.append(f"({format_duration(resets_at - now)})")
    return " ".join(parts + metric_marks(snapshot, metric, now))


def render_statusline(reads: Reads, now: datetime, health: Health | None = None) -> str:
    return " | ".join(
        f"{SHORT_NAMES[harness][0]} {_compact_text(read, now, countdown=True)}"
        for harness, read in reads.items()
    )


def render_tmux(reads: Reads, now: datetime, health: Health | None = None) -> str:
    return " | ".join(
        f"{SHORT_NAMES[harness][1]} {_compact_text(read, now, countdown=False)}"
        for harness, read in reads.items()
    )


def _window_line(
    snapshot: CollectorSnapshot, metric: QuotaMetric, now: datetime, restrictive: bool
) -> str:
    identity = metric.identity
    percent = format_percent(metric.remaining_percent, metric.precision)
    parts = [f"{window_label(metric)}: {percent} restante"]
    if identity.resets_at is not None:
        if has_renewed(metric, now):
            parts.append(f"renovação já passou ({format_local(identity.resets_at)})")
        else:
            left = format_duration(identity.resets_at - now)
            parts.append(f"renova em {format_local(identity.resets_at)} (faltam {left})")
    if restrictive:
        parts.append("mais restritiva")
    parts.extend(metric_marks(snapshot, metric, now))
    return "  " + "; ".join(parts)


def _index(snapshot: CollectorSnapshot, metric: QuotaMetric, now: datetime) -> SustainableIndex:
    return evaluate_sustainable_index(metric, DEFAULT_POLICIES[snapshot.harness], now)


def _collector_lines(harness: Harness, read: SnapshotRead, now: datetime) -> list[str]:
    name = HARNESS_NAMES[harness]
    if read.error is not None:
        return [f"{name}: {READ_ERROR_TEXTS[read.error]}"]
    snapshot = read.snapshot
    if snapshot is None:
        return [f"{name}: {NEVER_COLLECTED}; rode `{FIRST_READ_COMMANDS[harness]}`"]
    state = STATE_TEXTS[snapshot.status]
    if snapshot.failure_reason is not None:
        state += f" ({snapshot.failure_reason.value})"
    lines = [f"{name}: {state}"]
    if snapshot.last_success_at is not None:
        lines.append(f"  última leitura válida: {format_local(snapshot.last_success_at)}")
    if snapshot.last_attempt_at is not None:
        lines.append(f"  última tentativa: {format_local(snapshot.last_attempt_at)}")
    chosen = most_restrictive(snapshot.metrics, now)
    for metric in snapshot.metrics:
        lines.append(_window_line(snapshot, metric, now, metric is chosen))
        lines.append("    " + "; ".join(index_pieces(_index(snapshot, metric, now))))
    return lines


def _provider_lines(
    harness: Harness, read: SnapshotRead, health: HealthRead, now: datetime
) -> list[str]:
    source = SOURCES.get(HARNESS_PROVIDER[harness])
    entries = provider_entries(
        harness,
        read.snapshot,
        health.health,
        health.error,
        None if source is None else source.page,
        now,
    )
    return ["  " + "; ".join(entry.pieces) for entry in entries]


def render_summary(reads: Reads, now: datetime, health: Health | None = None) -> str:
    """Sem `health`, só os coletores."""
    blocks = []
    for harness, read in reads.items():
        lines = _collector_lines(harness, read, now)
        if health is not None:
            lines.extend(_provider_lines(harness, read, health[HARNESS_PROVIDER[harness]], now))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _index_document(index: SustainableIndex) -> dict:
    identity = index.identity
    return {
        "account": identity.account,
        "limit_group": identity.limit_group,
        "window": identity.window,
        "unit": index.unit,
        "reference_rate": index.reference_rate,
        "sustainable_rate": index.sustainable_rate,
        "ideal_balance": index.ideal_balance,
        "margin": index.margin,
        "relative_index": index.relative_index,
        "condition": index.condition,
        "unavailable_reason": index.unavailable_reason,
    }


def _cooldown_until(directory: Path, urls: tuple[str, ...], now: datetime) -> datetime | None:
    try:
        return cooldown.active_until(directory, urls, now)
    except OSError:  # corrompido ou ilegível: sem cooldown a mostrar
        return None


def read_cooldowns(state: Path, now: datetime) -> Cooldowns:
    """Os cooldowns em curso, sem rede nem trava."""
    targets = {
        Harness.OPENCODE_GO: (
            state / Harness.OPENCODE_GO.value,
            (opencode_go.ROUTES[0].url,),
        )
    }
    for provider, source in SOURCES.items():
        targets[provider] = (provider_directory(state, provider), source.urls)
    found = {
        target: _cooldown_until(directory, urls, now)
        for target, (directory, urls) in targets.items()
    }
    return {target: until for target, until in found.items() if until is not None}


def _cooldown_document(until: datetime | None) -> dict | None:
    return None if until is None else {"reason": "http_429", "until": _utc_text(until)}


def _harness_document(
    harness: Harness, read: SnapshotRead, health: Health, now: datetime, until: datetime | None
) -> dict:
    snapshot = read.snapshot
    coincidences = find_coincidences(snapshot, health[HARNESS_PROVIDER[harness]].health, now)
    return {
        "harness": harness.value,
        "error": None if read.error is None else read.error.value,
        "snapshot": None if snapshot is None else to_display_dict(snapshot, DEFAULT_POLICIES, now),
        "sustainable_index": None
        if snapshot is None
        else [_index_document(_index(snapshot, metric, now)) for metric in snapshot.metrics],
        "coincidences": [
            {
                "signal": item.signal,
                "failure_reason": item.failure_reason,
                "limit_group": item.limit_group,
                "window": item.window,
                "at": _utc_text(item.at),
                "incident_ids": [incident.id for incident in item.incidents],
            }
            for item in coincidences
        ],
        "cooldown": _cooldown_document(until),
    }


def _provider_document(
    provider: Provider, read: HealthRead, now: datetime, until: datetime | None
) -> dict:
    # O Google não tem fonte, e por isso não tem registro gravado.
    stored = None if provider is Provider.GOOGLE else read.health
    return {
        "provider": provider.value,
        "error": None if read.error is None else read.error.value,
        "current_state": current_state(read.health, now).value,
        "health": None if stored is None else health_to_dict(stored),
        "cooldown": _cooldown_document(until),
    }


def render_json(
    reads: Reads,
    now: datetime,
    health: Health | None = None,
    cooldowns: Cooldowns | None = None,
) -> str:
    """Envelope versionado; mudança incompatível exige subir `FORMAT_VERSION`."""
    health = health or {provider: HealthRead() for provider in Provider}
    cooldowns = cooldowns or {}
    document = {
        "format_version": FORMAT_VERSION,
        "generated_at": _utc_text(now),
        "harnesses": [
            _harness_document(harness, read, health, now, cooldowns.get(harness))
            for harness, read in reads.items()
        ],
        "providers": [
            _provider_document(provider, read, now, cooldowns.get(provider))
            for provider, read in health.items()
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2)


_RENDERERS = {
    None: render_summary,
    "json": render_json,
    "statusline": render_statusline,
    "tmux": render_tmux,
}


def _error_line(harness: Harness, error: ReadError) -> str:
    path = f"{harness.value}/snapshot.json"
    if error is ReadError.CORRUPT_STATE:
        return (
            f"metreo: {path} está corrompido ou é de outra versão e foi preservado; "
            'veja "Recuperação de estado local" no README'
        )
    return f"metreo: {path} não pôde ser lido; confira as permissões"


def _health_error_line(provider: Provider, error: ReadError) -> str:
    path = f"provider_health/{provider.value}/health.json"
    if error is ReadError.CORRUPT_STATE:
        return (
            f"metreo: {path} está corrompido ou é de outra versão e foi preservado; "
            'veja "Recuperação de estado local" no README'
        )
    return f"metreo: {path} não pôde ser lido; confira as permissões"


# As linhas compactas não leem a saúde dos provedores.
_WITH_HEALTH = (None, "json")


def status(fmt: str | None, now: datetime | None = None) -> int:
    """Imprime o estado no formato pedido; sai com 1 se algum arquivo não pôde ser lido."""
    # Nenhuma mensagem inclui o texto de uma exceção: ele pode citar o conteúdo do estado.
    try:
        now = now or datetime.now(UTC)
        state = files.state_dir()
        reads = read_all(state)
        health = read_health(state) if fmt in _WITH_HEALTH else {}
        extra = {"cooldowns": read_cooldowns(state, now)} if fmt == "json" else {}
        print(_RENDERERS[fmt](reads, now, health or None, **extra))
        failed = [_error_line(harness, read.error) for harness, read in reads.items() if read.error]
        failed += [
            _health_error_line(provider, read.error)
            for provider, read in health.items()
            if read.error
        ]
        for line in failed:
            print(line, file=sys.stderr)
    except Exception:
        print("metreo: erro interno do METREO", file=sys.stderr)
        return 1
    return 1 if failed else 0
