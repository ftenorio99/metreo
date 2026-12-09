"""Política de obsolescência por coletor e cálculo da atualidade na leitura (SPEC-4)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

from .snapshot import Harness, QuotaMetric
from .validation import SnapshotContractError, require_instance, to_utc


class Freshness(StrEnum):
    CURRENT = "current"
    STALE = "stale"


@dataclass(frozen=True)
class StalenessPolicy:
    max_age: timedelta | None = None

    def __post_init__(self) -> None:
        require_instance(self.max_age, timedelta, "max_age")
        if self.max_age <= timedelta(0):
            raise SnapshotContractError("o campo 'max_age' deve ser positivo")


# 180 s vem da captura do Claude Code na baseline e foi mantido para ele na SPEC-5: só uma
# resposta nova renova o horário, então uma sessão parada fica antiga. Para o Codex CLI, 180 s
# foi decidido na SPEC-6: uma falha já marca as séries `unavailable`, e o valor tolera várias
# coletas perdidas com o intervalo mínimo de 30 s. Para o OpenCode Go, 180 s foi decidido na
# SPEC-8, pelo mesmo motivo (intervalo de 30 s e prazo de 40 s por consulta). Para o
# Para o Antigravity, 180 s foi decidido na SPEC-7 pelo mesmo motivo. Para sobrepor um sem
# afetar os outros:
# `{**DEFAULT_POLICIES, Harness.ANTIGRAVITY: StalenessPolicy(...)}`.
DEFAULT_POLICIES: Mapping[Harness, StalenessPolicy] = MappingProxyType(
    {
        Harness.CLAUDE_CODE: StalenessPolicy(timedelta(seconds=180)),
        Harness.CODEX_CLI: StalenessPolicy(timedelta(seconds=180)),
        Harness.ANTIGRAVITY: StalenessPolicy(timedelta(seconds=180)),
        Harness.OPENCODE_GO: StalenessPolicy(timedelta(seconds=180)),
    }
)


def evaluate_freshness(
    metric: QuotaMetric, policy: StalenessPolicy, now: datetime
) -> Freshness | None:
    """Devolve `None` quando a métrica não tem valor."""
    require_instance(metric, QuotaMetric, "metric")
    require_instance(policy, StalenessPolicy, "policy")
    now = to_utc(now, "now")
    if metric.observed_at is None:
        return None
    resets_at = metric.identity.resets_at
    renewed = resets_at is not None and now >= resets_at
    from_future = metric.observed_at > now
    too_old = now - metric.observed_at > policy.max_age
    return Freshness.STALE if renewed or from_future or too_old else Freshness.CURRENT
