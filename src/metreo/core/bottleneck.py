"""Escolha da janela mais restritiva de um harness (issue #10)."""

from collections.abc import Iterable
from datetime import datetime

from .snapshot import Blocking, QuotaMetric


def has_renewed(metric: QuotaMetric, now: datetime) -> bool:
    resets_at = metric.identity.resets_at
    return resets_at is not None and resets_at <= now


def most_restrictive(metrics: Iterable[QuotaMetric], now: datetime) -> QuotaMetric | None:
    """Janela mais restritiva entre as que têm valor ou estão bloqueadas, ou `None`.

    Vêm primeiro as que ainda não renovaram; dentro do grupo, as bloqueadas e depois o menor
    percentual restante, com as sem valor por último. No empate, vale a ordem recebida.
    """

    def order(metric: QuotaMetric) -> tuple[bool, bool, bool, float]:
        value = metric.remaining_percent
        return (
            has_renewed(metric, now),
            metric.blocking is not Blocking.BLOCKED,
            value is None,
            0.0 if value is None else value,
        )

    candidates = (m for m in metrics if m.has_value or m.blocking is Blocking.BLOCKED)
    return min(candidates, key=order, default=None)
