"""Índice de Consumo Sustentável (ICS) de uma franquia num instante (F6, issue #13).

O ICS é o ritmo que gastaria o percentual restante exatamente até a renovação. Ele não garante
consumo futuro nem prevê nada: descreve só a leitura recebida no instante informado.

Limitação do Claude Code: chamadas que ele faz sozinho podem avançar o horário de captura sem
leitura nova de `rate_limits`, e o consumo fora desta máquina só aparece na próxima resposta
local. Um valor antigo pode então passar por atual e mostrar mais folga do que existe.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from metreo.core.bottleneck import has_renewed
from metreo.core.snapshot import Availability, QuotaIdentity, QuotaMetric, WindowKind
from metreo.core.staleness import Freshness, StalenessPolicy, evaluate_freshness
from metreo.core.validation import to_utc

_MICROSECOND = timedelta(microseconds=1)
_MICROSECONDS_PER_SECOND = 1_000_000
_HOUR_SECONDS = 3600
_DAY_SECONDS = 86400
# Faixa de equilíbrio, em pontos percentuais para cada lado, com o limite incluído.
_BALANCE_BAND = 1.0
# Casas decimais usadas só na classificação, para o ruído de ponto flutuante não mudar o limite.
_MARGIN_DIGITS = 6


class RateUnit(StrEnum):
    PERCENT_PER_HOUR = "percent_per_hour"
    PERCENT_PER_DAY = "percent_per_day"


class PaceCondition(StrEnum):
    SURPLUS = "surplus"
    BALANCED = "balanced"
    CONTENTION = "contention"


class IndexUnavailableReason(StrEnum):
    """Motivos de não haver cálculo, na ordem de precedência."""

    UNSUPPORTED_WINDOW = "unsupported_window"
    UNKNOWN_DURATION = "unknown_duration"
    NO_VALID_READING = "no_valid_reading"
    UNKNOWN_RESET = "unknown_reset"
    EXPIRED_RESET = "expired_reset"
    STALE_READING = "stale_reading"
    INCOMPATIBLE_RESET = "incompatible_reset"


@dataclass(frozen=True, kw_only=True)
class SustainableIndex:
    """Resultado sem arredondamento; o que não pôde ser calculado é `None`."""

    identity: QuotaIdentity
    unit: RateUnit | None = None
    reference_rate: float | None = None
    sustainable_rate: float | None = None
    ideal_balance: float | None = None
    margin: float | None = None
    relative_index: float | None = None
    condition: PaceCondition | None = None
    unavailable_reason: IndexUnavailableReason | None = None


def evaluate_sustainable_index(
    metric: QuotaMetric, policy: StalenessPolicy, now: datetime
) -> SustainableIndex:
    """Calcula o ICS da franquia em `now`, ou diz por que não há cálculo."""
    # Vem antes de tudo porque também valida os três argumentos.
    freshness = evaluate_freshness(metric, policy, now)
    now = to_utc(now, "now")
    identity = metric.identity
    duration = identity.window_duration

    unit = reference_rate = None
    unit_seconds = 0
    if duration is not None:
        if duration <= _DAY_SECONDS:
            unit, unit_seconds = RateUnit.PERCENT_PER_HOUR, _HOUR_SECONDS
        else:
            unit, unit_seconds = RateUnit.PERCENT_PER_DAY, _DAY_SECONDS
        reference_rate = 100 * unit_seconds / duration

    reason = _unavailable_reason(metric, freshness, now)
    if reason is not None:
        return SustainableIndex(
            identity=identity,
            unit=unit,
            reference_rate=reference_rate,
            unavailable_reason=reason,
        )

    remaining = metric.remaining_percent
    time_left = (identity.resets_at - now) // _MICROSECOND
    total = duration * _MICROSECONDS_PER_SECOND
    ideal_balance = 100 * time_left / total
    margin = remaining - ideal_balance
    return SustainableIndex(
        identity=identity,
        unit=unit,
        reference_rate=reference_rate,
        sustainable_rate=remaining * (unit_seconds * _MICROSECONDS_PER_SECOND) / time_left,
        ideal_balance=ideal_balance,
        margin=margin,
        # Equivale a `ICS / referência × 100`, com uma única divisão.
        relative_index=remaining * total / time_left,
        condition=_condition(margin),
    )


def _unavailable_reason(
    metric: QuotaMetric, freshness: Freshness | None, now: datetime
) -> IndexUnavailableReason | None:
    identity = metric.identity
    if identity.window_kind is not WindowKind.FIXED:
        return IndexUnavailableReason.UNSUPPORTED_WINDOW
    if identity.window_duration is None:
        return IndexUnavailableReason.UNKNOWN_DURATION
    if metric.availability is not Availability.AVAILABLE:
        return IndexUnavailableReason.NO_VALID_READING
    if identity.resets_at is None:
        return IndexUnavailableReason.UNKNOWN_RESET
    if has_renewed(metric, now):
        return IndexUnavailableReason.EXPIRED_RESET
    if freshness is Freshness.STALE:
        return IndexUnavailableReason.STALE_READING
    time_left = (identity.resets_at - now) // _MICROSECOND
    if time_left > identity.window_duration * _MICROSECONDS_PER_SECOND:
        return IndexUnavailableReason.INCOMPATIBLE_RESET
    return None


def _condition(margin: float) -> PaceCondition:
    rounded = round(margin, _MARGIN_DIGITS)
    if rounded > _BALANCE_BAND:
        return PaceCondition.SURPLUS
    if rounded < -_BALANCE_BAND:
        return PaceCondition.CONTENTION
    return PaceCondition.BALANCED
