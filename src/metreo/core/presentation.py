"""Textos e formatação que a CLI e a TUI mostram do mesmo jeito (issues #10 e #11)."""

import math
from datetime import datetime, timedelta

from .bottleneck import has_renewed
from .provider_health import (
    HealthState,
    Provider,
    ProviderHealth,
    QueryResult,
    current_state,
    has_valid_reading,
)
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
# Nomes curtos: o primeiro é o do `--statusline` e do rótulo do indicador; o segundo, do `--tmux`.
SHORT_NAMES = {
    Harness.CLAUDE_CODE: ("Claude", "CC"),
    Harness.CODEX_CLI: ("Codex", "CX"),
    Harness.ANTIGRAVITY: ("Antigravity", "AG"),
    Harness.OPENCODE_GO: ("OpenCode Go", "OC"),
}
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
# Comando que gera a primeira leitura de cada harness.
FIRST_READ_COMMANDS = {
    Harness.CLAUDE_CODE: "metreo claude collect",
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
    Harness.CLAUDE_CODE: "statusline e consulta de uso do Claude Code",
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
PROVIDER_NAMES = {
    Provider.ANTHROPIC: "Anthropic",
    Provider.OPENAI: "OpenAI",
    Provider.OPENCODE: "OpenCode",
    Provider.GOOGLE: "Google",
}
HEALTH_STATE_TEXTS = {
    HealthState.OPERATIONAL: "operacional",
    HealthState.MAINTENANCE: "em manutenção",
    HealthState.DEGRADED: "degradado",
    HealthState.PARTIAL_OUTAGE: "interrupção parcial",
    HealthState.MAJOR_OUTAGE: "interrupção geral",
    HealthState.UNKNOWN: "desconhecido",
}
# Como em `READ_ERROR_TEXTS`, as chaves são os valores de `ReadError`.
HEALTH_READ_ERROR_TEXTS = {
    "corrupt_state": "erro de leitura (arquivo corrompido ou de outra versão)",
    "unreadable": "erro de leitura (sem acesso ao arquivo)",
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


def format_long_duration(delta: timedelta) -> str:
    """As duas maiores unidades por extenso, truncada e sem a parte zerada."""
    minutes = int(delta.total_seconds() // 60)
    if minutes < 1:
        return "menos de 1 minuto"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = ((days, "dia"), (hours, "hora"), (minutes, "minuto"))
    first = next(index for index, (amount, _) in enumerate(parts) if amount)
    return " e ".join(
        f"{amount} {name}{'s' if amount > 1 else ''}"
        for amount, name in parts[first : first + 2]
        if amount
    )


def format_local(moment: datetime) -> str:
    """Horário local absoluto."""
    return moment.astimezone().strftime("%d/%m/%Y %H:%M")


def window_label(metric: QuotaMetric) -> str:
    """A janela, com o grupo de limites antes dela quando não é o `default`."""
    identity = metric.identity
    if identity.limit_group == "default":
        return identity.window
    return f"{identity.limit_group} {identity.window}"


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


def format_decimal(value: float) -> str:
    """Uma casa decimal, com vírgula."""
    return f"{value:.1f}".replace(".", ",")


def health_texts(
    provider: Provider, health: ProviderHealth | None, error: str | None, now: datetime
) -> list[str]:
    """`provedor X: estado`; depois, a causa de um `desconhecido` e a falha da última consulta."""
    state = current_state(health, now)
    texts = [f"provedor {PROVIDER_NAMES[provider]}: {HEALTH_STATE_TEXTS[state]}"]
    failed = health is not None and health.result is QueryResult.FAILED
    if state is HealthState.UNKNOWN:
        if error is not None:
            texts.append(HEALTH_READ_ERROR_TEXTS[error])
        elif health is None:
            texts.append("nunca consultado; rode `metreo health collect`")
        elif health.result is QueryResult.NO_SOURCE:
            texts.append("sem fonte pública oficial")
        elif health.last_success_at is not None:
            moment = format_local(health.last_success_at)
            if has_valid_reading(health, now):
                texts.append("a fonte não informou o estado")
            elif health.last_success_at > now:
                texts.append(f"última consulta válida no futuro ({moment})")
            else:
                texts.append(f"última consulta válida há mais de 15 minutos ({moment})")
    if failed:
        texts.append(f"última consulta falhou: {FAILURE_TEXTS[health.failure_reason]}")
    return texts
