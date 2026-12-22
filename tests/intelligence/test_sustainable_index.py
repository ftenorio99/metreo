"""Índice de Consumo Sustentável por franquia (issue #13)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from metreo.core.snapshot import (
    Availability,
    Blocking,
    Completeness,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    SnapshotContractError,
    Source,
    WindowKind,
)
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.sustainable_index import (
    IndexUnavailableReason,
    PaceCondition,
    RateUnit,
    SustainableIndex,
    evaluate_sustainable_index,
)

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
POLICY = DEFAULT_POLICIES[Harness.CLAUDE_CODE]
SECRET = "sk9Q7secretTOKEN123"
HOUR = 3600
DAY = 86400
MICROSECOND = timedelta(microseconds=1)
DURATIONS = {"5h": 5 * HOUR, "1d": DAY, "25h": 25 * HOUR, "7d": 7 * DAY, "monthly": 30 * DAY}


def metric(
    remaining=40.0,
    time_left: float | None = 2.5 * HOUR,
    *,
    window="5h",
    kind=WindowKind.FIXED,
    availability=Availability.AVAILABLE,
    age=timedelta(0),
    account=None,
    limit_group="default",
    **identity_overrides,
) -> QuotaMetric:
    """Métrica lida há `age`, numa janela que renova `time_left` segundos depois de `NOW`."""
    fields = {
        "harness": Harness.CLAUDE_CODE,
        "account": account,
        "limit_group": limit_group,
        "window": window,
        "window_kind": kind,
        "window_duration": DURATIONS.get(window),
        "resets_at": None if time_left is None else NOW + timedelta(seconds=time_left),
    }
    has_value = remaining is not None
    return QuotaMetric(
        identity=QuotaIdentity(**(fields | identity_overrides)),
        remaining_percent=remaining,
        availability=availability,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CLAUDE_STATUSLINE,
        blocking=Blocking.UNKNOWN,
        observed_at=NOW - age if has_value else None,
    )


def evaluate(subject: QuotaMetric, now: datetime = NOW) -> SustainableIndex:
    return evaluate_sustainable_index(subject, POLICY, now)


def assert_without_calculation(result: SustainableIndex, reason: IndexUnavailableReason):
    assert result.unavailable_reason is reason
    assert result.sustainable_rate is None
    assert result.ideal_balance is None
    assert result.margin is None
    assert result.relative_index is None
    assert result.condition is None


@pytest.mark.parametrize(
    ("window", "remaining", "time_left", "reference", "rate", "ideal", "margin", "index", "state"),
    [
        ("5h", 75, 2.5 * HOUR, 20, 30, 50, 25, 150, PaceCondition.SURPLUS),
        ("5h", 20, 2.5 * HOUR, 20, 8, 50, -30, 40, PaceCondition.CONTENTION),
        ("7d", 50, 3.5 * DAY, 100 / 7, 100 / 7, 50, 0, 100, PaceCondition.BALANCED),
        ("5h", 10, 0.25 * HOUR, 20, 40, 5, 5, 200, PaceCondition.SURPLUS),
    ],
)
def test_prd_scenarios(
    window, remaining, time_left, reference, rate, ideal, margin, index, state
) -> None:
    result = evaluate(metric(remaining, time_left, window=window))

    assert result.reference_rate == pytest.approx(reference, rel=1e-9)
    assert result.sustainable_rate == pytest.approx(rate, rel=1e-9)
    assert result.ideal_balance == pytest.approx(ideal, rel=1e-9)
    assert result.margin == pytest.approx(margin, rel=1e-9)
    assert result.relative_index == pytest.approx(index, rel=1e-9)
    assert result.condition is state
    assert result.unavailable_reason is None


@pytest.mark.parametrize(
    ("window", "time_left", "unit"),
    [
        ("5h", HOUR, RateUnit.PERCENT_PER_HOUR),
        ("1d", HOUR, RateUnit.PERCENT_PER_HOUR),
        ("25h", HOUR, RateUnit.PERCENT_PER_DAY),
        ("7d", 2 * HOUR, RateUnit.PERCENT_PER_DAY),
        ("monthly", HOUR, RateUnit.PERCENT_PER_DAY),
    ],
)
def test_unit_depends_only_on_nominal_duration(window, time_left, unit) -> None:
    assert evaluate(metric(time_left=time_left, window=window)).unit is unit


@pytest.mark.parametrize(
    ("remaining", "time_left", "state"),
    [
        (49, 2.5 * HOUR, PaceCondition.BALANCED),
        (51, 2.5 * HOUR, PaceCondition.BALANCED),
        (51.01, 2.5 * HOUR, PaceCondition.SURPLUS),
        (48.99, 2.5 * HOUR, PaceCondition.CONTENTION),
        # Diferença exata de 1 pp que o ponto flutuante devolve um pouco acima de 1.
        (2.2, 216, PaceCondition.BALANCED),
    ],
)
def test_condition_band(remaining, time_left, state) -> None:
    assert evaluate(metric(remaining, time_left)).condition is state


@pytest.mark.parametrize(
    ("subject", "reason"),
    [
        (metric(kind=WindowKind.ROLLING), IndexUnavailableReason.UNSUPPORTED_WINDOW),
        (metric(kind=WindowKind.UNKNOWN), IndexUnavailableReason.UNSUPPORTED_WINDOW),
        (metric(window="monthly", window_duration=None), IndexUnavailableReason.UNKNOWN_DURATION),
        (metric(None, availability=Availability.WAITING), IndexUnavailableReason.NO_VALID_READING),
        (metric(availability=Availability.UNAVAILABLE), IndexUnavailableReason.NO_VALID_READING),
        (metric(time_left=None), IndexUnavailableReason.UNKNOWN_RESET),
        (metric(time_left=-1), IndexUnavailableReason.EXPIRED_RESET),
        (metric(age=timedelta(hours=1)), IndexUnavailableReason.STALE_READING),
        (metric(age=timedelta(seconds=-1)), IndexUnavailableReason.STALE_READING),
        (metric(time_left=6 * HOUR), IndexUnavailableReason.INCOMPATIBLE_RESET),
        # Precedência: o motivo permanente da janela vem antes do da leitura.
        (
            metric(window="rolling", kind=WindowKind.ROLLING, age=timedelta(hours=1)),
            IndexUnavailableReason.UNSUPPORTED_WINDOW,
        ),
    ],
)
def test_unavailable_reasons(subject, reason) -> None:
    assert_without_calculation(evaluate(subject), reason)


def test_reference_and_unit_survive_without_calculation() -> None:
    expired = evaluate(metric(40, 0))
    assert_without_calculation(expired, IndexUnavailableReason.EXPIRED_RESET)
    assert expired.reference_rate == pytest.approx(20)
    assert expired.unit is RateUnit.PERCENT_PER_HOUR

    unknown = evaluate(metric(window="monthly", window_duration=None))
    assert unknown.reference_rate is None
    assert unknown.unit is None


def test_time_left_equal_to_duration_is_calculated() -> None:
    result = evaluate(metric(100, 5 * HOUR))

    assert result.ideal_balance == 100
    assert result.relative_index == 100
    assert result.condition is PaceCondition.BALANCED


def test_time_left_beyond_duration_is_incompatible() -> None:
    result = evaluate(metric(100, 5 * HOUR + 1))

    assert_without_calculation(result, IndexUnavailableReason.INCOMPATIBLE_RESET)


def test_one_microsecond_left_gives_finite_values() -> None:
    subject = metric(100, 1)

    result = evaluate(subject, subject.identity.resets_at - MICROSECOND)

    assert result.unavailable_reason is None
    assert 0 < result.sustainable_rate < float("inf")
    assert 0 < result.relative_index < float("inf")


def test_nothing_remaining() -> None:
    result = evaluate(metric(0, 2.5 * HOUR))

    assert result.sustainable_rate == 0
    assert result.relative_index == 0
    assert result.margin == -50
    assert result.condition is PaceCondition.CONTENTION
    # Saldo ideal de 1 pp: 180 s de uma janela de 5 h.
    assert evaluate(metric(0, 180)).condition is PaceCondition.BALANCED


def test_freshness_limit() -> None:
    at_limit = metric(age=timedelta(seconds=180))
    past_limit = metric(age=timedelta(seconds=180) + MICROSECOND)

    assert evaluate(at_limit).unavailable_reason is None
    assert_without_calculation(evaluate(past_limit), IndexUnavailableReason.STALE_READING)


def test_result_depends_only_on_the_arguments() -> None:
    subject = metric()

    first = evaluate(subject)
    later = evaluate(subject, NOW + timedelta(seconds=60))

    assert later.unavailable_reason is None
    assert later.sustainable_rate != first.sustainable_rate
    assert evaluate(subject) == first


def test_each_quota_is_evaluated_on_its_own() -> None:
    subjects = [
        metric(75, account="ana", limit_group="default"),
        metric(20, account="bia", limit_group="default"),
        metric(50, account="ana", limit_group="opus"),
    ]
    alone = [evaluate(subject) for subject in subjects]

    together = [evaluate(subject) for subject in reversed(subjects)]

    assert together == alone[::-1]
    assert [result.identity for result in alone] == [subject.identity for subject in subjects]


@pytest.mark.parametrize(
    "arguments",
    [
        (metric(kind=WindowKind.ROLLING), POLICY, datetime(2026, 12, 7, 15, 0)),
        (SECRET, POLICY, NOW),
        (metric(kind=WindowKind.ROLLING), SECRET, NOW),
        (metric(kind=WindowKind.ROLLING), POLICY, SECRET),
    ],
)
def test_invalid_arguments_are_rejected_without_leaking_values(arguments) -> None:
    with pytest.raises(SnapshotContractError) as error:
        evaluate_sustainable_index(*arguments)

    assert SECRET not in str(error.value)
    assert error.value.__cause__ is None


def test_now_in_another_timezone_gives_the_same_result() -> None:
    subject = metric()

    elsewhere = NOW.astimezone(timezone(timedelta(hours=-3)))

    assert evaluate(subject, elsewhere) == evaluate(subject)
