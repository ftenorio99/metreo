"""Texto do cartão de um harness a partir da leitura do estado e de um instante. Sem E/S."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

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
from metreo.core.snapshot import CollectorSnapshot, CollectorStatus, Harness, QuotaMetric
from metreo.storage.snapshots import SnapshotRead

COLLECTING = "coletando…"
RESTRICTIVE = "mais restritiva"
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


@dataclass(frozen=True)
class CardText:
    highlight: str
    body: str = ""


def bar(value: float, cells: int) -> str:
    """Barra do % restante: só `0` fica vazia e só `100` fica toda cheia."""
    value = round(value, 6)
    filled = math.floor(value * cells / 100)
    if value > 0:
        filled = max(filled, 1)
    return "█" * filled + "░" * (cells - filled)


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


def _failure(snapshot: CollectorSnapshot, width: int) -> list[str]:
    if snapshot.last_success_at is None:
        lines = ["sem leitura válida"]
    else:
        success = format_local(snapshot.last_success_at)
        lines = _field("última coleta bem-sucedida", success, width)
    return [
        *lines,
        *_field("última tentativa", format_local(snapshot.last_attempt_at), width),
        *_field("motivo", FAILURE_TEXTS[snapshot.failure_reason], width),
    ]


def _renewal(metric: QuotaMetric, now: datetime) -> list[str]:
    resets_at = metric.identity.resets_at
    if resets_at is None:
        return []
    if has_renewed(metric, now):
        return [f"renovação já passou ({format_local(resets_at)})"]
    return [f"renova em {format_local(resets_at)}", f"faltam {format_duration(resets_at - now)}"]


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
            *_renewal(metric, now),
            *_marked(metric_marks(snapshot, metric, now)),
        ]
    return "\n".join(_pack(pieces, width))


def _window_lines(
    snapshot: CollectorSnapshot,
    metric: QuotaMetric,
    now: datetime,
    restrictive: bool,
    width: int,
    bar_cells: int,
) -> list[str]:
    head = [f"{metric.identity.window:<7}"]
    if metric.remaining_percent is not None:
        head.append(bar(metric.remaining_percent, bar_cells))
    head.append(format_percent(metric.remaining_percent, metric.precision))
    details = _renewal(metric, now)
    if restrictive:
        details.append(RESTRICTIVE)
    details.extend(_marked(window_marks(snapshot, metric, now)))
    return [" ".join(head), *_pack(details, width, _INDENT)]


def _windows(snapshot: CollectorSnapshot, now: datetime, width: int, bar_cells: int) -> list[str]:
    chosen = most_restrictive(snapshot.metrics, now)
    groups: dict[str, list[QuotaMetric]] = {}
    for metric in snapshot.metrics:
        groups.setdefault(metric.identity.limit_group, []).append(metric)
    lines: list[str] = []
    # `default` não tem título: vem primeiro, para não parecer parte de outro grupo.
    for group in sorted(groups, key=lambda name: name != "default"):
        if group != "default":
            lines.append(group)
        for metric in groups[group]:
            lines.extend(_window_lines(snapshot, metric, now, metric is chosen, width, bar_cells))
    return lines


def card_text(
    harness: Harness,
    read: SnapshotRead,
    now: datetime,
    *,
    width: int,
    bar_cells: int,
    collecting: bool = False,
) -> CardText:
    """Destaque do gargalo e, abaixo, o estado, a procedência e todas as janelas."""
    body = [COLLECTING] if collecting else []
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
        return CardText("--", "\n".join(message + body))
    body.append(f"{STATE_SYMBOLS[snapshot.status]} {STATE_TEXTS[snapshot.status]}")
    body.extend(_field("fonte", SOURCE_TEXTS[harness], width))
    if snapshot.status is CollectorStatus.FAILED:
        body.extend(_failure(snapshot, width))
    windows = _windows(snapshot, now, width, bar_cells)
    if windows:
        body.append("")
        body.extend(windows)
    return CardText(_highlight(snapshot, now, width), "\n".join(body))
