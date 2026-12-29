"""A frase de cada janela: quanto resta, quanto falta e quanto dá para gastar (issue #86).

A taxa é o ritmo sustentável do ICS. A ordem dos motivos de não haver conta é própria daqui
e não muda a de `evaluate_sustainable_index`, que o `status --json` expõe.
"""

import math
from dataclasses import replace
from datetime import datetime, timedelta

from metreo.core.bottleneck import has_renewed
from metreo.core.presentation import format_decimal, format_long_duration
from metreo.core.snapshot import Availability, Precision, QuotaMetric, WindowKind
from metreo.core.staleness import StalenessPolicy
from metreo.core.validation import to_utc

from .sustainable_index import RateUnit, evaluate_sustainable_index

# A `monthly` fixa do OpenCode Go vem sem duração: a frase a calcula como de 31 dias.
_MONTH_SECONDS = 31 * 86400
_UNITS = {
    RateUnit.PERCENT_PER_HOUR: (timedelta(hours=1), "por hora"),
    RateUnit.PERCENT_PER_DAY: (timedelta(days=1), "por dia"),
}


def _value_forms(metric: QuotaMetric) -> tuple[str, str, str]:
    """O percentual no presente, no passado e depois de `dizia`."""
    value = round(metric.remaining_percent, 6)
    if value == 0:
        return "Não resta nada", "não restava nada", "0%"
    if value < 1:
        return "Resta menos de 1%", "restava menos de 1%", "menos de 1%"
    about = "cerca de " if metric.precision is Precision.ESTIMATED else ""
    number = f"{about}{math.floor(value)}%"
    if value < 2:
        return f"Resta {number}", f"restava {number}", number
    return f"Restam {number}", f"restavam {number}", number


def _rate_text(rate: float, precision: Precision) -> str:
    text = format_decimal(rate)
    if rate > 0 and text == "0,0":
        return "menos de 0,1%"
    about = "cerca de " if precision is Precision.ESTIMATED else ""
    return f"{about}{text}%"


def spending_sentence(metric: QuotaMetric, policy: StalenessPolicy, now: datetime) -> str:
    """A frase da janela em `now`, ou o motivo de não haver conta."""
    now = to_utc(now, "now")
    if metric.remaining_percent is None:
        return "Ainda não há leitura desta janela"
    present, past, said = _value_forms(metric)
    if metric.observed_at > now:
        return "A leitura tem horário no futuro; confira o relógio"
    age = now - metric.observed_at
    ago = f"há {format_long_duration(age)}"
    if has_renewed(metric, now):
        return f"A renovação já passou; a última leitura é de {ago}"
    if age > policy.max_age:
        return f"Leitura antiga, de {ago}: {past}"
    if metric.availability is Availability.UNAVAILABLE:
        return f"Sem leitura válida agora; a última, de {ago}, dizia {said}"

    identity = metric.identity
    if identity.window_kind is WindowKind.ROLLING:
        return f"{present}, mas esta janela renova aos poucos, então não há conta de gasto"
    duration = identity.window_duration
    fixed = identity.window_kind is WindowKind.FIXED
    if fixed and duration is None and identity.window == "monthly":
        duration = _MONTH_SECONDS
        metric = replace(metric, identity=replace(identity, window_duration=duration))
    if not fixed or duration is None:
        return f"{present}, mas a duração desta janela não é conhecida"
    if identity.resets_at is None:
        return f"{present}, mas a hora da renovação não foi informada"
    left = identity.resets_at - now
    if left > timedelta(seconds=duration):
        return f"{present}, mas a hora da renovação não bate com a duração da janela"

    remaining = format_long_duration(left)
    index = evaluate_sustainable_index(metric, policy, now)
    unit, per = _UNITS[index.unit]
    if round(metric.remaining_percent, 6) == 0 or left < unit:
        return f"{present} e a renovação é em {remaining}"
    verb = "falta" if remaining.startswith("1 ") and " e " not in remaining else "faltam"
    rate = _rate_text(index.sustainable_rate, metric.precision)
    return f"{present} e {verb} {remaining}, então dá para gastar {rate} {per}"
