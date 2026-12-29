"""A frase de cada janela (issue #86, CA1 a CA5)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from metreo.core.snapshot import Availability, Harness, Precision, WindowKind
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.spending import spending_sentence
from test_status_cli import NOW, metric

POLICY = DEFAULT_POLICIES[Harness.CODEX_CLI]
WEEK_LEFT = timedelta(days=3, hours=4)


def week(value=53.0, resets_in=WEEK_LEFT, **options):
    return metric(value=value, window="7d", resets_in=resets_in, **options)


def say(found) -> str:
    return spending_sentence(found, POLICY, NOW)


def reshaped(found, **identity):
    return replace(found, identity=replace(found.identity, **identity))


def test_seven_days_with_an_exact_reading() -> None:
    """CA1."""
    assert say(week()) == "Restam 53% e faltam 3 dias e 4 horas, então dá para gastar 16,7% por dia"


@pytest.mark.parametrize(
    ("rate", "text"),
    [(16.76, "16,8%"), (0.05, "0,1%"), (0.04, "menos de 0,1%")],
)
def test_rate_is_rounded_to_the_nearest_tenth(rate, text) -> None:
    """CA1: a um dia da renovação, a taxa por dia é o próprio restante."""
    assert say(week(rate, timedelta(days=1))).endswith(f"então dá para gastar {text} por dia")


@pytest.mark.parametrize(
    ("window", "duration", "resets_in", "per"),
    [
        ("5h", 18000, timedelta(hours=2), "por hora"),
        ("1d", 86400, timedelta(hours=2), "por hora"),
        ("2d", 172800, timedelta(days=1), "por dia"),
        ("7d", 604800, timedelta(days=2), "por dia"),
    ],
)
def test_windows_up_to_a_day_use_the_hour(window, duration, resets_in, per) -> None:
    """CA2."""
    found = reshaped(metric(resets_in=resets_in), window=window, window_duration=duration)
    assert say(found).endswith(per)


def test_fixed_monthly_window_without_duration_has_a_daily_rate() -> None:
    """CA2: a única exceção a "duração não conhecida"."""
    found = metric(value=53.0, window="monthly", resets_in=timedelta(days=10))
    assert say(found) == "Restam 53% e faltam 10 dias, então dá para gastar 5,3% por dia"
    assert found.identity.window_duration is None


@pytest.mark.parametrize(
    ("found", "text"),
    [
        (metric(value=53.0, resets_in=timedelta(minutes=40)), "40 minutos"),
        (week(resets_in=timedelta(hours=23, minutes=59)), "23 horas e 59 minutos"),
        (metric(value=53.0, resets_in=timedelta(seconds=59)), "menos de 1 minuto"),
    ],
)
def test_less_than_one_unit_left_has_no_rate(found, text) -> None:
    """CA3."""
    assert say(found) == f"Restam 53% e a renovação é em {text}"


def test_exactly_one_unit_left_has_a_rate() -> None:
    """CA3."""
    found = metric(value=53.0, resets_in=timedelta(hours=1))
    assert say(found) == "Restam 53% e falta 1 hora, então dá para gastar 53,0% por hora"
    assert say(week(resets_in=timedelta(days=1))).startswith("Restam 53% e falta 1 dia, então")


@pytest.mark.parametrize(
    ("left", "text"),
    [
        (timedelta(days=3, minutes=30), "faltam 3 dias,"),
        (timedelta(days=1, hours=4, minutes=59), "faltam 1 dia e 4 horas,"),
        (timedelta(days=2, hours=1), "faltam 2 dias e 1 hora,"),
    ],
)
def test_duration_uses_the_two_largest_units_in_words(left, text) -> None:
    """CA4."""
    assert text in say(week(resets_in=left))


@pytest.mark.parametrize(
    ("value", "present", "past", "said"),
    [
        (0.0, "Não resta nada", "não restava nada", "0%"),
        (0.4, "Resta menos de 1%", "restava menos de 1%", "menos de 1%"),
        (1.9, "Resta 1%", "restava 1%", "1%"),
        (53.9, "Restam 53%", "restavam 53%", "53%"),
    ],
)
def test_percent_forms(value, present, past, said) -> None:
    """CA4 e CA5: inteiro arredondado para baixo, nas três formas."""
    assert say(week(value)).startswith(present)
    assert say(week(value, age=timedelta(minutes=4))).endswith(f": {past}")
    down = week(value, availability=Availability.UNAVAILABLE)
    assert say(down).endswith(f"dizia {said}")


def test_nothing_left_has_no_rate() -> None:
    """CA4."""
    assert say(week(0.0)) == "Não resta nada e a renovação é em 3 dias e 4 horas"


def test_estimated_reading_says_about() -> None:
    """CA4."""
    estimated = {"precision": Precision.ESTIMATED}
    assert say(week(**estimated)) == (
        "Restam cerca de 53% e faltam 3 dias e 4 horas, então dá para gastar cerca de 16,7% por dia"
    )
    assert say(week(0.5, **estimated)) == (
        "Resta menos de 1% e faltam 3 dias e 4 horas, então dá para gastar cerca de 0,2% por dia"
    )
    assert "cerca de" not in say(week(0.0, **estimated))
    for options in ({"age": timedelta(minutes=4)}, {"availability": Availability.UNAVAILABLE}):
        assert "cerca de" not in say(week(0.0, **estimated, **options))
        assert "cerca de 53%" in say(week(**estimated, **options))


ROLLING = reshaped(
    metric(value=53.0), window="rolling", window_kind=WindowKind.ROLLING, window_duration=None
)
UNKNOWN_KIND = reshaped(week(), window_kind=WindowKind.UNKNOWN)
OLD = {"age": timedelta(minutes=12)}
DOWN = {"availability": Availability.UNAVAILABLE}
PAST = {"resets_in": timedelta(minutes=-1)}


@pytest.mark.parametrize(
    ("found", "text"),
    [
        (week(None, **DOWN), "Ainda não há leitura desta janela"),
        (
            week(age=timedelta(minutes=-1), **PAST),
            "A leitura tem horário no futuro; confira o relógio",
        ),
        (week(**PAST, **OLD), "A renovação já passou; a última leitura é de há 12 minutos"),
        (week(**OLD), "Leitura antiga, de há 12 minutos: restavam 53%"),
        (week(**OLD, **DOWN), "Leitura antiga, de há 12 minutos: restavam 53%"),
        (
            week(age=timedelta(minutes=2), **DOWN),
            "Sem leitura válida agora; a última, de há 2 minutos, dizia 53%",
        ),
        (
            ROLLING,
            "Restam 53%, mas esta janela renova aos poucos, então não há conta de gasto",
        ),
        (UNKNOWN_KIND, "Restam 53%, mas a duração desta janela não é conhecida"),
        (week(resets_in=None), "Restam 53%, mas a hora da renovação não foi informada"),
        (week(0.0, resets_in=None), "Não resta nada, mas a hora da renovação não foi informada"),
        (
            week(resets_in=timedelta(days=8)),
            "Restam 53%, mas a hora da renovação não bate com a duração da janela",
        ),
    ],
)
def test_without_calculation_says_the_first_reason_and_no_rate(found, text) -> None:
    """CA5."""
    assert say(found) == text


def test_reading_of_exactly_180_seconds_still_counts() -> None:
    """CA5: só com mais de 180 s a leitura é antiga."""
    assert "então dá para gastar" in say(week(age=timedelta(seconds=180)))
    assert say(week(age=timedelta(seconds=181))).startswith("Leitura antiga, de há 3 minutos")
