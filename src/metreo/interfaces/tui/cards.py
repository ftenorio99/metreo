"""Texto do cartão de um harness a partir da leitura do estado e de um instante. Sem E/S.

O cartão tem três partes: o destaque do gargalo; as janelas, cada uma com a linha da franquia
e a do ritmo; e, por último, o estado do coletor, a fonte e o provedor.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from metreo.collectors.provider_status import SOURCES
from metreo.core.bottleneck import has_renewed, most_restrictive
from metreo.core.presentation import (
    EMPTY_MARKS,
    FAILURE_TEXTS,
    FIRST_READ_COMMANDS,
    NEVER_COLLECTED,
    READ_ERROR_TEXTS,
    SOURCE_TEXTS,
    STATE_TEXTS,
    format_duration,
    format_local,
    format_percent,
    metric_marks,
    window_marks,
)
from metreo.core.provider_health import HARNESS_PROVIDER, HealthState
from metreo.core.snapshot import CollectorSnapshot, CollectorStatus, Harness, QuotaMetric
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.presentation import ProviderEntry, index_pieces, provider_entries
from metreo.intelligence.sustainable_index import (
    PaceCondition,
    SustainableIndex,
    evaluate_sustainable_index,
)
from metreo.storage.provider_health import HealthRead
from metreo.storage.snapshots import SnapshotRead

COLLECTING = "coletando…"
# Antes das marcas que valem para todas as janelas do cartão.
ALL_WINDOWS = "todas as janelas"
_SEPARATOR = " · "
_INDENT = "  "

# Símbolos de uma coluna: o estado se lê sem depender de cor.
STATE_SYMBOLS = {
    CollectorStatus.OK: "●",
    CollectorStatus.WAITING: "◌",
    CollectorStatus.FAILED: "✗",
    CollectorStatus.ABSENT: "∅",
    CollectorStatus.DISABLED: "⊘",
}
NEVER_COLLECTED_SYMBOL = "○"
READ_ERROR_SYMBOL = "!"
MARK_SYMBOLS = {
    "bloqueado": "■",
    "bloqueio desconhecido": "□",
    "falha": STATE_SYMBOLS[CollectorStatus.FAILED],
    "ausente": STATE_SYMBOLS[CollectorStatus.ABSENT],
    "indisponível": "×",
    "aguardando": STATE_SYMBOLS[CollectorStatus.WAITING],
    "antigo": "◷",
    "estimado": "≈",
    "parcial": "◐",
    "completude desconhecida": "?",
}
CONDITION_SYMBOLS = {
    PaceCondition.SURPLUS: "▲",
    PaceCondition.BALANCED: "=",
    PaceCondition.CONTENTION: "▼",
}
HEALTH_SYMBOLS = {
    HealthState.OPERATIONAL: "✓",
    HealthState.MAINTENANCE: "◇",
    HealthState.DEGRADED: "◒",
    HealthState.PARTIAL_OUTAGE: "◑",
    HealthState.MAJOR_OUTAGE: "✖",
    HealthState.UNKNOWN: "¿",
}
COINCIDENCE_SYMBOL = "≡"
IDEAL_MARKER = "┃"
GROUP_SYMBOL = "▸"
# A janela do destaque, apontada na lista quando há mais de uma.
RESTRICTIVE_MARK = "◀ gargalo"


@dataclass(frozen=True)
class CardText:
    highlight: str
    body: str = ""


def _cells_of(value: float, cells: int) -> int:
    """Células de um percentual: piso, com mínimo de uma acima de 0."""
    value = round(value, 6)
    filled = math.floor(value * cells / 100)
    return max(filled, 1) if value > 0 else filled


def bar(value: float, cells: int, ideal: float | None = None) -> str:
    """Barra do % restante: só `0` fica vazia e só `100` fica toda cheia.

    O marcador do saldo ideal entra entre as células, sem substituir nenhuma, e usa a mesma
    conta da parte cheia, para nunca contradizer os números.
    """
    filled = _cells_of(value, cells)
    text = "█" * filled + "░" * (cells - filled)
    if ideal is None:
        return text
    position = _cells_of(ideal, cells)
    return text[:position] + IDEAL_MARKER + text[position:]


def _pack(pieces: Iterable[str], width: int, indent: str = "") -> list[str]:
    """Junta os pedaços em linhas de até `width` colunas, sem partir nenhum deles."""
    lines: list[str] = []
    for piece in pieces:
        if lines and len(lines[-1]) + len(_SEPARATOR) + len(piece) <= width:
            lines[-1] += _SEPARATOR + piece
        else:
            lines.append(indent + piece)
    return lines


def _marked(marks: Iterable[str]) -> list[str]:
    return [f"{MARK_SYMBOLS[mark]} {mark}" for mark in marks]


def _field(label: str, value: str, width: int) -> list[str]:
    """`rótulo: valor`; sem espaço, o valor desce inteiro para a linha de baixo."""
    line = f"{label}: {value}"
    return [line] if len(line) <= width else [f"{label}:", _INDENT + value]


def _failure(snapshot: CollectorSnapshot, now: datetime, width: int) -> list[str]:
    if snapshot.last_success_at is None:
        lines = ["sem leitura válida"]
    else:
        success = format_when(snapshot.last_success_at, now)
        lines = _field("última coleta bem-sucedida", success, width)
    return [
        *lines,
        *_field("última tentativa", format_when(snapshot.last_attempt_at, now), width),
        *_field("motivo", FAILURE_TEXTS[snapshot.failure_reason], width),
    ]


def format_when(moment: datetime, now: datetime) -> str:
    """Horário local absoluto; o ano só aparece quando não é o corrente."""
    local = moment.astimezone()
    if local.year == now.astimezone().year:
        return local.strftime("%d/%m %H:%M")
    return format_local(moment)


def _renewal(metric: QuotaMetric, now: datetime, *, labeled: bool) -> list[str]:
    """No destaque, com os rótulos; na linha da janela, só o horário e a contagem."""
    resets_at = metric.identity.resets_at
    if resets_at is None:
        return []
    moment = format_when(resets_at, now)
    if has_renewed(metric, now):
        return [f"renovação já passou ({moment})"]
    countdown = format_duration(resets_at - now)
    return [f"renova em {moment}", f"faltam {countdown}"] if labeled else [moment, countdown]


def _window_label(metric: QuotaMetric) -> str:
    identity = metric.identity
    if identity.limit_group == "default":
        return identity.window
    return f"{identity.limit_group} {identity.window}"


def _highlight(snapshot: CollectorSnapshot, now: datetime, width: int) -> str:
    metric = most_restrictive(snapshot.metrics, now)
    if metric is None:
        mark = EMPTY_MARKS.get(snapshot.status)
        pieces = ["--", *_marked([] if mark is None else [mark])]
    else:
        pieces = [
            format_percent(metric.remaining_percent, metric.precision),
            _window_label(metric),
            *_renewal(metric, now, labeled=True),
            *_marked(metric_marks(snapshot, metric, now)),
        ]
    return "\n".join(_pack(pieces, width))


def _flow(lines: list[str], pieces: Iterable[str], width: int, indent: str) -> list[str]:
    """Os pedaços seguem na última linha enquanto cabem; o resto desce, recuado sob a barra."""
    lines = list(lines)
    for piece in pieces:
        if len(lines[-1]) + len(_SEPARATOR) + len(piece) <= width:
            lines[-1] += _SEPARATOR + piece
        else:
            lines.append(indent + piece)
    return lines


def _window_lines(
    snapshot: CollectorSnapshot,
    metric: QuotaMetric,
    now: datetime,
    marks: list[str],
    width: int,
    bar_cells: int,
    label: int,
) -> list[str]:
    """A linha da franquia (janela, barra, %, renovação e marcas) e, abaixo, a do ritmo."""
    index = evaluate_sustainable_index(metric, DEFAULT_POLICIES[snapshot.harness], now)
    drawn = ""
    if metric.remaining_percent is not None:
        drawn = bar(metric.remaining_percent, bar_cells, index.ideal_balance)
    # A coluna da barra tem sempre a largura da barra com marcador, para alinhar os percentuais.
    percent = format_percent(metric.remaining_percent, metric.precision)
    head = f"{metric.identity.window:<{label}}{drawn:<{bar_cells + 1}} {percent:>4}"
    indent = " " * label
    lines = _flow([head], [*_renewal(metric, now, labeled=False), *marks], width, indent)
    first, *others = _index_pieces(index)
    # O ritmo começa noutra linha, a não ser que continue uma que já desceu por falta de espaço.
    lines = _flow(lines, [first], width, indent) if len(lines) > 1 else [*lines, indent + first]
    return _flow(lines, others, width, indent)


def _index_pieces(index: SustainableIndex) -> list[str]:
    """A condição vem primeiro: é o que se lê de relance; a taxa e o saldo ideal a explicam."""
    pieces = index_pieces(index)
    if index.condition is None:
        return pieces
    *numbers, condition = pieces
    return [f"{CONDITION_SYMBOLS[index.condition]} {condition}", *numbers]


def _entry_lines(entry: ProviderEntry, width: int) -> list[str]:
    """Símbolo no primeiro pedaço; os demais descem recuados."""
    first, *others = entry.pieces
    symbol = COINCIDENCE_SYMBOL if entry.kind == "coincidence" else HEALTH_SYMBOLS[entry.state]
    lines = _pack([f"{symbol} {first}", *others], width, _INDENT)
    lines[0] = lines[0].removeprefix(_INDENT)
    return lines


def _provider_block(
    harness: Harness, read: SnapshotRead, health: HealthRead, now: datetime, width: int
) -> str:
    source = SOURCES.get(HARNESS_PROVIDER[harness])
    entries = provider_entries(
        harness,
        read.snapshot,
        health.health,
        health.error,
        None if source is None else source.page,
        now,
    )
    # Os incidentes ficam nos alertas (bloco do painel e tecla `a`): aqui, só o estado do
    # provedor e a coincidência com um sinal local, que os alertas não mostram.
    shown = [entry for entry in entries if entry.kind in ("state", "coincidence")]
    return "\n".join(line for entry in shown for line in _entry_lines(entry, width))


def _windows(
    snapshot: CollectorSnapshot, now: datetime, width: int, bar_cells: int
) -> tuple[list[str], list[str]]:
    """As linhas das janelas e as marcas comuns a todas, que saem uma vez só, fora delas."""
    metrics = snapshot.metrics
    marks = [_marked(window_marks(snapshot, metric, now)) for metric in metrics]
    shared: list[str] = []
    if len(metrics) > 1:
        shared = [mark for mark in marks[0] if all(mark in found for found in marks)]
        marks = [[mark for mark in found if mark not in shared] for found in marks]
    # Com uma janela só, o destaque já é ela.
    chosen = most_restrictive(metrics, now) if len(metrics) > 1 else None
    label = max((len(metric.identity.window) for metric in metrics), default=0) + 2
    groups: dict[str, list[tuple[QuotaMetric, list[str]]]] = {}
    for metric, found in zip(metrics, marks, strict=True):
        if metric is chosen:
            found = [*found, RESTRICTIVE_MARK]
        groups.setdefault(metric.identity.limit_group, []).append((metric, found))
    lines: list[str] = []
    # `default` não tem título: vem primeiro, para não parecer parte de outro grupo.
    for group in sorted(groups, key=lambda name: name != "default"):
        if group != "default":
            lines.append(f"{GROUP_SYMBOL} {group}")
        for metric, found in groups[group]:
            lines.extend(_window_lines(snapshot, metric, now, found, width, bar_cells, label))
    return lines, shared


def card_text(
    harness: Harness,
    read: SnapshotRead,
    now: datetime,
    *,
    width: int,
    bar_cells: int,
    collecting: bool = False,
    health: HealthRead | None = None,
) -> CardText:
    """Destaque do gargalo; abaixo, as janelas e, por último, o estado, a fonte e o provedor."""
    card = _collector_card(harness, read, now, width, bar_cells, collecting)
    if health is None:
        return card
    provider = _provider_block(harness, read, health, now, width)
    return CardText(card.highlight, f"{card.body}\n{provider}")


def _collector_card(
    harness: Harness,
    read: SnapshotRead,
    now: datetime,
    width: int,
    bar_cells: int,
    collecting: bool,
) -> CardText:
    progress = [COLLECTING] if collecting else []
    snapshot = read.snapshot
    if snapshot is None:
        # Sem snapshot não há candidata a gargalo: o destaque é `--`.
        if read.error is not None:
            message = [f"{READ_ERROR_SYMBOL} {READ_ERROR_TEXTS[read.error]}"]
        else:
            message = [
                f"{NEVER_COLLECTED_SYMBOL} {NEVER_COLLECTED}",
                f"rode `{FIRST_READ_COMMANDS[harness]}`",
            ]
        return CardText("--", "\n".join(message + progress))
    windows, shared = _windows(snapshot, now, width, bar_cells)
    state = [
        f"{STATE_SYMBOLS[snapshot.status]} {STATE_TEXTS[snapshot.status]}",
        *progress,
        f"fonte: {SOURCE_TEXTS[harness]}",
    ]
    body = [*windows, ""] if windows else []
    body.extend(_pack(state, width))
    if shared:
        body.extend(_pack([ALL_WINDOWS, *shared], width))
    if snapshot.status is CollectorStatus.FAILED:
        body.extend(_failure(snapshot, now, width))
    return CardText(_highlight(snapshot, now, width), "\n".join(body))
