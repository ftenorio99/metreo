"""Textos e formatação que a CLI e a TUI mostram do mesmo jeito (issues #10 e #11)."""

import math
from datetime import datetime, timedelta

from .bottleneck import has_renewed
from .snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaMetric,
)
from .staleness import DEFAULT_POLICIES, Freshness, evaluate_freshness

HARNESS_NAMES = {
    Harness.CLAUDE_CODE: "Claude Code",
    Harness.CODEX_CLI: "Codex CLI",
    Harness.ANTIGRAVITY: "Antigravity",
    Harness.OPENCODE_GO: "OpenCode Go",
}
# Comando que gera a primeira leitura de cada harness.
FIRST_READ_COMMANDS = {
    Harness.CLAUDE_CODE: "metreo claude install",
    Harness.CODEX_CLI: "metreo codex collect",
    Harness.ANTIGRAVITY: "metreo antigravity collect",
    Harness.OPENCODE_GO: "metreo opencode-go collect",
}
NEVER_COLLECTED = "nunca foi coletado ou não está instalado"
STATE_TEXTS = {
    CollectorStatus.OK: "ok",
    CollectorStatus.WAITING: "aguardando leitura",
    CollectorStatus.FAILED: "falha na coleta",
    CollectorStatus.ABSENT: "harness não encontrado",
    CollectorStatus.DISABLED: "desabilitado",
}
# As chaves são os valores de `storage.snapshots.ReadError`, que `core` não importa.
READ_ERROR_TEXTS = {
    "corrupt_state": "erro de leitura (snapshot corrompido ou de outra versão)",
    "unreadable": "erro de leitura (sem acesso ao snapshot)",
}
# De onde vem a leitura de cada harness.
SOURCE_TEXTS = {
    Harness.CLAUDE_CODE: "statusline do Claude Code",
    Harness.CODEX_CLI: "app-server do Codex CLI",
    Harness.ANTIGRAVITY: "comando /usage do agy",
    Harness.OPENCODE_GO: "API do OpenCode Go",
}
# Só o código fechado vira texto: nada de mensagem de exceção ou saída de coletor.
FAILURE_TEXTS = {
    FailureReason.TIMEOUT: "tempo esgotado",
    FailureReason.PROCESS_ERROR: "erro no processo consultado",
    FailureReason.NETWORK_ERROR: "erro de rede",
    FailureReason.AUTH_ERROR: "falha de autenticação",
    FailureReason.HTTP_ERROR: "erro HTTP do serviço",
    FailureReason.INVALID_RESPONSE: "resposta inválida",
    FailureReason.SCHEMA_DRIFT: "formato da resposta mudou",
    FailureReason.INTERNAL_ERROR: "erro interno do METREO",
}
# Marca de um harness sem janela candidata a gargalo.
EMPTY_MARKS = {CollectorStatus.FAILED: "falha", CollectorStatus.ABSENT: "ausente"}


def format_percent(value: float | None, precision: Precision) -> str:
    """% restante, inteiro arredondado para baixo; sem valor, `--`."""
    if value is None:
        return "--"
    value = round(value, 6)
    text = "<1%" if 0 < value < 1 else f"{math.floor(value)}%"
    return f"~{text}" if precision is Precision.ESTIMATED else text


def format_duration(delta: timedelta) -> str:
    """As duas maiores unidades, truncada."""
    minutes = int(delta.total_seconds() // 60)
    if minutes < 1:
        return "<1m"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d{hours}h"
    if hours:
        return f"{hours}h{minutes}m"
    return f"{minutes}m"


def format_local(moment: datetime) -> str:
    """Horário local absoluto."""
    return moment.astimezone().strftime("%d/%m/%Y %H:%M")


def metric_marks(snapshot: CollectorSnapshot, metric: QuotaMetric, now: datetime) -> list[str]:
    marks = []
    if metric.blocking is Blocking.BLOCKED:
        marks.append("bloqueado")
    if snapshot.status is CollectorStatus.FAILED:
        marks.append("falha")
    elif snapshot.status is CollectorStatus.ABSENT:
        marks.append("ausente")
    elif metric.availability is Availability.UNAVAILABLE:
        marks.append("indisponível")
    freshness = evaluate_freshness(metric, DEFAULT_POLICIES[snapshot.harness], now)
    if freshness is Freshness.STALE or (not metric.has_value and has_renewed(metric, now)):
        marks.append("antigo")
    return marks


def window_marks(snapshot: CollectorSnapshot, metric: QuotaMetric, now: datetime) -> list[str]:
    """Todos os atributos fora do normal de uma janela, que a TUI mostra combinados.

    O `status` continua só com `metric_marks`.
    """
    marks = metric_marks(snapshot, metric, now)
    if metric.blocking is Blocking.UNKNOWN:
        marks.insert(0, "bloqueio desconhecido")
    if metric.availability is Availability.WAITING:
        marks.append("aguardando")
    elif metric.availability is Availability.UNAVAILABLE and "indisponível" not in marks:
        marks.append("indisponível")
    if metric.precision is Precision.ESTIMATED:
        marks.append("estimado")
    if metric.completeness is Completeness.PARTIAL:
        marks.append("parcial")
    elif metric.completeness is Completeness.UNKNOWN:
        marks.append("completude desconhecida")
    return marks
