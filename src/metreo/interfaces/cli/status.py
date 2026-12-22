"""Comando `metreo status`: exibe o estado compartilhado sem coletar (issue #10).

Só lê: não inicia subprocesso, não acessa a rede, não obtém trava nem grava nada.
"""

import json
import sys
from collections.abc import Mapping
from datetime import UTC, datetime

from metreo.core.bottleneck import has_renewed, most_restrictive
from metreo.core.presentation import (
    EMPTY_MARKS,
    FIRST_READ_COMMANDS,
    HARNESS_NAMES,
    NEVER_COLLECTED,
    READ_ERROR_TEXTS,
    STATE_TEXTS,
    format_duration,
    format_local,
    format_percent,
    metric_marks,
)
from metreo.core.serialization import to_display_dict
from metreo.core.snapshot import CollectorSnapshot, CollectorStatus, Harness, QuotaMetric
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.storage import files
from metreo.storage.snapshots import ReadError, SnapshotRead, read_all

FORMAT_VERSION = 1

# Harness -> nome em `--statusline` e em `--tmux`.
_SHORT_NAMES = {
    Harness.CLAUDE_CODE: ("Claude", "CC"),
    Harness.CODEX_CLI: ("Codex", "CX"),
    Harness.ANTIGRAVITY: ("Antigravity", "AG"),
    Harness.OPENCODE_GO: ("OpenCode Go", "OC"),
}

Reads = Mapping[Harness, SnapshotRead]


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


def render_statusline(reads: Reads, now: datetime) -> str:
    return " | ".join(
        f"{_SHORT_NAMES[harness][0]} {_compact_text(read, now, countdown=True)}"
        for harness, read in reads.items()
    )


def render_tmux(reads: Reads, now: datetime) -> str:
    return " | ".join(
        f"{_SHORT_NAMES[harness][1]} {_compact_text(read, now, countdown=False)}"
        for harness, read in reads.items()
    )


def _window_line(
    snapshot: CollectorSnapshot, metric: QuotaMetric, now: datetime, restrictive: bool
) -> str:
    identity = metric.identity
    name = identity.window
    if identity.limit_group != "default":
        name = f"{identity.limit_group} {name}"
    parts = [f"{name}: {format_percent(metric.remaining_percent, metric.precision)} restante"]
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


def _summary_block(harness: Harness, read: SnapshotRead, now: datetime) -> str:
    name = HARNESS_NAMES[harness]
    if read.error is not None:
        return f"{name}: {READ_ERROR_TEXTS[read.error]}"
    snapshot = read.snapshot
    if snapshot is None:
        return f"{name}: {NEVER_COLLECTED}; rode `{FIRST_READ_COMMANDS[harness]}`"
    state = STATE_TEXTS[snapshot.status]
    if snapshot.failure_reason is not None:
        state += f" ({snapshot.failure_reason.value})"
    lines = [f"{name}: {state}"]
    if snapshot.last_success_at is not None:
        lines.append(f"  última leitura válida: {format_local(snapshot.last_success_at)}")
    if snapshot.last_attempt_at is not None:
        lines.append(f"  última tentativa: {format_local(snapshot.last_attempt_at)}")
    chosen = most_restrictive(snapshot.metrics, now)
    lines.extend(
        _window_line(snapshot, metric, now, metric is chosen) for metric in snapshot.metrics
    )
    return "\n".join(lines)


def render_summary(reads: Reads, now: datetime) -> str:
    return "\n\n".join(_summary_block(harness, read, now) for harness, read in reads.items())


def render_json(reads: Reads, now: datetime) -> str:
    """Envelope versionado; mudança incompatível exige subir `FORMAT_VERSION`."""
    utc = now.astimezone(UTC).replace(tzinfo=None)
    document = {
        "format_version": FORMAT_VERSION,
        "generated_at": utc.isoformat(timespec="microseconds") + "Z",
        "harnesses": [
            {
                "harness": harness.value,
                "error": None if read.error is None else read.error.value,
                "snapshot": None
                if read.snapshot is None
                else to_display_dict(read.snapshot, DEFAULT_POLICIES, now),
            }
            for harness, read in reads.items()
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


def status(fmt: str | None, now: datetime | None = None) -> int:
    """Imprime o estado no formato pedido; sai com 1 se algum snapshot não pôde ser lido."""
    # Nenhuma mensagem inclui o texto de uma exceção: ele pode citar o conteúdo do estado.
    try:
        now = now or datetime.now(UTC)
        reads = read_all(files.state_dir())
        print(_RENDERERS[fmt](reads, now))
        failed = [(harness, read.error) for harness, read in reads.items() if read.error]
        for harness, error in failed:
            print(_error_line(harness, error), file=sys.stderr)
    except Exception:
        print("metreo: erro interno do METREO", file=sys.stderr)
        return 1
    return 1 if failed else 0
