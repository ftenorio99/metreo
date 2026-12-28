"""Resultados de coleta e combinação com o snapshot anterior."""

from datetime import timedelta

import pytest
from factories import (
    RESET,
    T0,
    at,
    empty_metric,
    identity,
    metric,
    result,
    weekly,
)

from metreo.core.drift import DriftCategory, DriftFinding
from metreo.core.merge import discard_readings, merge_snapshot
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    FailureReason,
    Harness,
    SnapshotContractError,
    Source,
    WindowKind,
)

OK = CollectorStatus.OK
WAITING = CollectorStatus.WAITING
FAILED = CollectorStatus.FAILED
ABSENT = CollectorStatus.ABSENT
DISABLED = CollectorStatus.DISABLED
UNAVAILABLE = Availability.UNAVAILABLE

BREAKING = DriftFinding(
    path=("a",), category=DriftCategory.MISSING, expected=("string",), found=None, count=1
)
WARNING = DriftFinding(
    path=(), category=DriftCategory.UNKNOWN_FIELDS, expected=None, found=None, count=2
)


def failed(seconds=0, **overrides):
    overrides.setdefault("failure_reason", FailureReason.TIMEOUT)
    return result(FAILED, seconds, **overrides)


def apply(*results, now=None):
    snapshot = None
    for item in results:
        snapshot = merge_snapshot(snapshot, item, now or at(1000))
    return snapshot


def two_series():
    return result(metrics=(metric(), metric(identity=weekly(), remaining_percent=80)))


def test_merge_rejects_other_harness() -> None:
    """CA7."""
    with pytest.raises(SnapshotContractError):
        merge_snapshot(apply(result()), result(WAITING, harness=Harness.CODEX_CLI), at(1))


@pytest.mark.parametrize(
    "build",
    [
        lambda: result(metrics=()),
        lambda: result(WAITING, metrics=(metric(),)),
        lambda: failed(metrics=(metric(),)),
        lambda: result(ABSENT, metrics=(metric(),)),
        lambda: result(DISABLED, metrics=(metric(),)),
        lambda: result(FAILED),
        lambda: result(failure_reason=FailureReason.TIMEOUT),
        lambda: result(WAITING, failure_reason=FailureReason.TIMEOUT),
        lambda: result(metrics=(metric(), metric())),
        lambda: result(metrics=(metric(availability=UNAVAILABLE),)),
        lambda: result(harness=Harness.CODEX_CLI),
        lambda: result(drift_findings=(BREAKING,)),
        lambda: result(WAITING, drift_findings=(WARNING,)),
        lambda: failed(drift_findings=(WARNING,)),
        lambda: result(generation=-1),
        lambda: result(ABSENT, failure_reason=FailureReason.TIMEOUT),
        lambda: result(DISABLED, failure_reason=FailureReason.TIMEOUT),
        lambda: result(ABSENT, drift_findings=(WARNING,)),
        lambda: result(DISABLED, drift_findings=(WARNING,)),
    ],
)
def test_forbidden_results(build) -> None:
    """CA8."""
    with pytest.raises(SnapshotContractError):
        build()


def test_failure_preserves_last_valid_reading() -> None:
    """CA9."""
    first = apply(result())
    broken = merge_snapshot(first, failed(60), at(61))
    assert broken.metrics[0].remaining_percent == 40
    assert broken.metrics[0].availability is UNAVAILABLE
    assert broken.last_success_at == first.last_success_at
    assert broken.last_attempt_at == at(60)
    assert broken.failure_reason is FailureReason.TIMEOUT
    recovered = merge_snapshot(broken, result(seconds=120), at(121))
    assert recovered.failure_reason is None
    assert recovered.status is OK


@pytest.mark.parametrize("all_empty", [False, True])
def test_series_without_value_keeps_last_value(all_empty) -> None:
    """CA10."""
    first = apply(two_series())
    other = (
        empty_metric(identity=weekly())
        if all_empty
        else metric(identity=weekly(), remaining_percent=70, observed_at=at(60))
    )
    merged = merge_snapshot(first, result(seconds=60, metrics=(empty_metric(), other)), at(61))
    kept = merged.metrics[0]
    assert (kept.remaining_percent, kept.observed_at, kept.availability) == (40, T0, UNAVAILABLE)
    assert merged.last_success_at == (T0 if all_empty else at(60))


def test_reported_blocking_replaces_and_unknown_does_not_erase() -> None:
    """CA10."""
    first = apply(result(metrics=(metric(blocking=Blocking.FREE),)))
    blocked = merge_snapshot(
        first, result(seconds=1, metrics=(empty_metric(blocking=Blocking.BLOCKED),)), at(2)
    )
    assert blocked.metrics[0].blocking is Blocking.BLOCKED
    assert blocked.metrics[0].remaining_percent == 40
    again = merge_snapshot(blocked, result(seconds=3, metrics=(empty_metric(),)), at(4))
    assert again.metrics[0].blocking is Blocking.BLOCKED


def test_unknown_blocking_does_not_erase_on_series_without_value() -> None:
    """CA10."""
    snapshot = apply(
        result(metrics=(empty_metric(blocking=Blocking.BLOCKED),)),
        result(seconds=1, metrics=(empty_metric(),)),
    )
    assert snapshot.metrics[0].blocking is Blocking.BLOCKED
    assert snapshot.metrics[0].remaining_percent is None
    assert snapshot.last_success_at is None


@pytest.mark.parametrize("complete", [True, False])
def test_missing_series_depends_on_listing(complete) -> None:
    """CA11."""
    merged = apply(two_series(), result(seconds=1, complete_listing=complete))
    if complete:
        assert len(merged.metrics) == 1
    else:
        assert merged.metrics[1].remaining_percent == 80
        assert merged.metrics[1].availability is UNAVAILABLE


@pytest.mark.parametrize("status", [WAITING, FAILED, ABSENT, DISABLED])
@pytest.mark.parametrize("has_previous", [True, False])
def test_non_ok_states(status, has_previous) -> None:
    """CA12."""
    previous = apply(result()) if has_previous else None
    item = failed(60) if status is FAILED else result(status, 60)
    merged = merge_snapshot(previous, item, at(61))
    assert merged.status is status
    assert merged.status_at == at(60)
    assert merged.last_success_at == (T0 if has_previous else None)
    expected_attempt = (T0 if has_previous else None) if status is DISABLED else at(60)
    assert merged.last_attempt_at == expected_attempt
    if has_previous:
        expected = Availability.AVAILABLE if status is WAITING else UNAVAILABLE
        assert merged.metrics[0].availability is expected
        assert merged.metrics[0].remaining_percent == 40
    else:
        assert merged.metrics == ()


def test_last_success_is_latest_observation_not_read_time() -> None:
    """CA13."""
    yesterday = T0 - timedelta(days=1)
    old = apply(result(metrics=(metric(observed_at=yesterday),)))
    assert old.last_success_at == yesterday


def test_last_success_ignores_preserved_series() -> None:
    """CA13: numa listagem incompleta, só contam os valores recebidos."""
    first = apply(
        result(
            metrics=(
                metric(observed_at=at(-100)),
                metric(identity=weekly(), observed_at=at(-1)),
            )
        )
    )
    merged = merge_snapshot(first, result(seconds=1, metrics=(metric(observed_at=at(-50)),)), at(2))
    assert merged.metrics[1].observed_at == at(-1)
    assert merged.last_success_at == at(-50)


@pytest.mark.parametrize(
    ("seconds", "now", "applied"),
    [
        (99, 200, False),
        (100, 200, True),
        (99, 100, False),
        (50, 60, True),  # `status_at` no futuro: o relógio esteve adiantado
    ],
)
def test_result_order(seconds, now, applied) -> None:
    """CA14."""
    previous = apply(result(seconds=100))
    merged = merge_snapshot(previous, result(WAITING, seconds), at(now))
    assert (merged is not previous) is applied


def reset_case(stored, received, observed=None, kind=WindowKind.FIXED):
    first = apply(result(metrics=(metric(identity=identity(resets_at=stored)),)))
    new = metric(
        identity=identity(resets_at=received, window_kind=kind),
        observed_at=observed or at(10),
    )
    merged = merge_snapshot(first, result(seconds=10, metrics=(new,)), at(11))
    return merged.metrics[0].identity.resets_at


def test_oscillating_reset() -> None:
    """CA15."""
    second = timedelta(seconds=1)
    assert reset_case(RESET, RESET + 60 * second) == RESET
    assert reset_case(RESET, RESET - 60 * second) == RESET
    assert reset_case(RESET, RESET + 61 * second) == RESET + 61 * second
    assert reset_case(RESET, RESET - 61 * second) == RESET - 61 * second
    assert reset_case(RESET, None) == RESET
    # Guardado já vencido quando o dado novo foi produzido.
    assert reset_case(RESET, RESET + 30 * second, observed=RESET) == RESET + 30 * second
    assert reset_case(RESET, RESET + 30 * second, kind=WindowKind.ROLLING) == RESET + 30 * second


def assert_discarded(snapshot, item) -> None:
    """Com `now` anterior a `status_at`, a regra de ordem não descarta: só a `generation`."""
    for now in (at(1), at(20)):
        assert merge_snapshot(snapshot, item, now) is snapshot


def started_before_deactivation(status):
    return failed(5) if status is FAILED else result(seconds=5)


@pytest.mark.parametrize("old_status", [OK, FAILED])
def test_collection_started_before_deactivation_never_reactivates(old_status) -> None:
    """CA25: o resultado antigo leva a `generation` lida antes da desativação."""
    started_before = started_before_deactivation(old_status)
    first = apply(result())

    # Sem reabilitar e reabilitando durante a coleta (reabilitar não muda o snapshot).
    disabled = merge_snapshot(first, result(DISABLED, 10), at(10))
    assert_discarded(disabled, started_before)

    # Depois de uma coleta nova já aplicada.
    fresh = merge_snapshot(disabled, result(seconds=12, generation=1), at(13))
    assert fresh.status is OK
    assert_discarded(fresh, started_before)

    # Após desativar duas vezes: a coleta iniciada entre as duas também é descartada.
    twice = merge_snapshot(disabled, result(DISABLED, 15), at(15))
    assert twice.generation == 2
    assert_discarded(twice, result(seconds=12, generation=1))
    assert_discarded(twice, started_before)


@pytest.mark.parametrize("old_status", [OK, FAILED])
def test_deactivation_without_previous_snapshot(old_status) -> None:
    """CA25."""
    disabled = merge_snapshot(None, result(DISABLED, 10), at(10))
    assert disabled.generation == 1
    assert_discarded(disabled, started_before_deactivation(old_status))


@pytest.mark.parametrize("status", [OK, WAITING, ABSENT])
def test_first_snapshot_adopts_result_generation(status) -> None:
    """CA12."""
    assert merge_snapshot(None, result(status, generation=3), at(1)).generation == 3


def test_disabled_is_always_applied_and_new_collection_follows() -> None:
    """CA26."""
    newer = apply(result(seconds=100))
    disabled = merge_snapshot(newer, result(DISABLED, 50, generation=99), at(200))
    assert (disabled.status, disabled.generation) == (DISABLED, 1)
    enabled = merge_snapshot(disabled, result(seconds=60, generation=1), at(200))
    assert (enabled.status, enabled.generation) == (OK, 1)
    assert enabled.metrics[0].availability is Availability.AVAILABLE


def test_invalid_series_does_not_freeze_the_others() -> None:
    """CA28: o coletor entrega a série inválida sem valor."""
    merged = apply(
        two_series(),
        result(
            seconds=60,
            metrics=(
                empty_metric(),
                metric(identity=weekly(), remaining_percent=75, observed_at=at(60)),
            ),
        ),
    )
    assert [m.remaining_percent for m in merged.metrics] == [40, 75]
    assert merged.status is OK


def test_drift_findings_lifecycle() -> None:
    """CA23."""
    warned = apply(result(drift_findings=(WARNING,)))
    assert warned.drift_findings == (WARNING,)
    for item in (result(WAITING, 1), failed(1), result(ABSENT, 1), result(DISABLED, 1)):
        assert merge_snapshot(warned, item, at(2)).drift_findings == (WARNING,)
    broken = merge_snapshot(
        warned,
        failed(1, failure_reason=FailureReason.SCHEMA_DRIFT, drift_findings=(BREAKING,)),
        at(2),
    )
    assert broken.drift_findings == (BREAKING,)
    assert merge_snapshot(broken, result(seconds=3), at(4)).drift_findings == ()


def test_blocking_and_absence_survive_merge() -> None:
    """CA4."""
    merged = apply(result(metrics=(metric(remaining_percent=0),)), failed(1))
    assert merged.metrics[0].blocking is Blocking.UNKNOWN
    empty = apply(result(metrics=(empty_metric(),)), failed(1))
    assert empty.metrics[0].remaining_percent is None


def test_other_collector_source_is_supported() -> None:
    codex = metric(identity=identity(harness=Harness.CODEX_CLI), source=Source.CODEX_APP_SERVER)
    merged = apply(result(harness=Harness.CODEX_CLI, metrics=(codex,)))
    assert merged.harness is Harness.CODEX_CLI


@pytest.mark.parametrize(
    ("last", "status", "reason"),
    [
        (two_series(), WAITING, None),
        (result(WAITING), WAITING, None),
        (failed(5), FAILED, FailureReason.TIMEOUT),
    ],
    ids=["ok", "waiting", "failed"],
)
def test_discard_readings(last, status, reason):
    """Issue #70, CA10."""
    previous = apply(two_series(), last)
    discarded = discard_readings(previous, at(60))
    assert discarded.generation == previous.generation + 1
    assert (discarded.status, discarded.failure_reason) == (status, reason)
    assert discarded.last_attempt_at == previous.last_attempt_at
    assert discarded.status_at == at(60)
    assert (discarded.metrics, discarded.last_success_at, discarded.drift_findings) == (
        (),
        None,
        (),
    )
