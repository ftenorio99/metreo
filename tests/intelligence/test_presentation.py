"""Números do ICS nas telas (issue #15)."""

import pytest

from metreo.intelligence.presentation import index_pieces
from metreo.intelligence.sustainable_index import PaceCondition, RateUnit, SustainableIndex
from test_status_cli import metric


def pieces(rate=1.0, ideal=1.0, margin=0.0, condition=PaceCondition.BALANCED) -> list[str]:
    index = SustainableIndex(
        identity=metric().identity,
        unit=RateUnit.PERCENT_PER_HOUR,
        sustainable_rate=rate,
        ideal_balance=ideal,
        margin=margin,
        condition=condition,
    )
    return index_pieces(index)


@pytest.mark.parametrize(
    ("value", "text"),
    [(0.0, "0,0"), (0.001, "<0,1"), (0.049, "<0,1"), (0.06, "0,1"), (33.333, "33,3")],
)
def test_rate_and_ideal_balance_have_one_decimal(value, text) -> None:
    """CA4: acima de 0 nunca sai `0,0`."""
    assert pieces(rate=value, ideal=value)[:2] == [f"ICS {text} %/h", f"saldo ideal {text}%"]


@pytest.mark.parametrize(
    ("margin", "condition", "text"),
    [
        (1.01, PaceCondition.SURPLUS, "folga +1,0 pp"),
        (-30.0, PaceCondition.CONTENTION, "contenção -30,0 pp"),
        (0.04, PaceCondition.BALANCED, "equilíbrio 0,0 pp"),
        (-0.04, PaceCondition.BALANCED, "equilíbrio 0,0 pp"),
        (-0.5, PaceCondition.BALANCED, "equilíbrio -0,5 pp"),
    ],
)
def test_difference_is_signed_and_the_condition_is_the_engine_one(margin, condition, text) -> None:
    """CA4."""
    assert pieces(margin=margin, condition=condition)[2] == text
