"""Janela mais restritiva de um harness (issue #10, CA5)."""

from datetime import timedelta

import pytest
from factories import T0, empty_metric, identity, metric, weekly

from metreo.core.bottleneck import most_restrictive
from metreo.core.snapshot import Blocking

RENEWED = T0 - timedelta(hours=1)


def five_hours(remaining=40, **overrides):
    return metric(remaining_percent=remaining, **overrides)


def seven_days(remaining=40, **overrides):
    return metric(identity=weekly(), remaining_percent=remaining, **overrides)


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        ([five_hours(), seven_days()], 0),
        ([seven_days(10), five_hours(50, blocking=Blocking.BLOCKED)], 1),
        ([five_hours(10), empty_metric(identity=weekly(), blocking=Blocking.BLOCKED)], 1),
        (
            [
                empty_metric(blocking=Blocking.BLOCKED),
                seven_days(90, blocking=Blocking.BLOCKED),
            ],
            1,
        ),
        ([five_hours(5, identity=identity(resets_at=RENEWED)), seven_days(60)], 1),
        ([five_hours(5, identity=identity(resets_at=T0)), seven_days(60)], 1),
        (
            [
                five_hours(30, identity=identity(resets_at=RENEWED)),
                metric(identity=weekly(resets_at=RENEWED), remaining_percent=20),
            ],
            1,
        ),
        ([five_hours(60, identity=identity(resets_at=None)), seven_days(70)], 0),
        ([empty_metric()], None),
        ([], None),
    ],
    ids=[
        "empate",
        "bloqueada-contra-livre",
        "bloqueada-sem-valor",
        "bloqueada-sem-valor-por-ultimo",
        "renovada-perde",
        "renova-agora",
        "todas-renovadas",
        "sem-renovacao",
        "sem-candidata",
        "vazio",
    ],
)
def test_most_restrictive(metrics, expected) -> None:
    chosen = most_restrictive(metrics, T0)
    assert chosen is (None if expected is None else metrics[expected])
