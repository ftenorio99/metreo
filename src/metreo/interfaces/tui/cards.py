"""Texto do cartão de um harness a partir da leitura do estado e de um instante. Sem E/S."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from metreo.core.bottleneck import has_renewed, most_restrictive
from metreo.core.presentation import (
    EMPTY_MARKS,
    FIRST_READ_COMMANDS,
    NEVER_COLLECTED,
    READ_ERROR_TEXTS,
    STATE_TEXTS,
    format_duration,
    format_local,
    format_percent,
    metric_marks,
)
from metreo.core.snapshot import CollectorSnapshot, CollectorStatus, Harness, QuotaMetric
from metreo.storage.snapshots import SnapshotRead

COLLECTING = "coletando…"
RESTRICTIVE = "mais restritiva"
_SEPARATOR = " · "
_INDENT = "  "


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
        pieces = ["--"] if mark is None else ["--", mark]
    else:
        pieces = [
            format_percent(metric.remaining_percent, metric.precision),
            _window_label(metric),
            *_renewal(metric, now),
            *metric_marks(snapshot, metric, now),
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
    details.extend(metric_marks(snapshot, metric, now))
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
    """Destaque do gargalo e, abaixo, o estado e todas as janelas."""
    body = [COLLECTING] if collecting else []
    snapshot = read.snapshot
    if snapshot is None:
        # Sem snapshot não há candidata a gargalo: o destaque é `--`.
        if read.error is not None:
            message = [READ_ERROR_TEXTS[read.error]]
        else:
            message = [NEVER_COLLECTED, f"rode `{FIRST_READ_COMMANDS[harness]}`"]
        return CardText("--", "\n".join(message + body))
    if snapshot.status is not CollectorStatus.OK:
        body.append(STATE_TEXTS[snapshot.status])
    windows = _windows(snapshot, now, width, bar_cells)
    if windows:
        if body:
            body.append("")
        body.extend(windows)
    return CardText(_highlight(snapshot, now, width), "\n".join(body))
