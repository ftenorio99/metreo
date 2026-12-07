"""Identidade, atributos, validação e invariantes do snapshot."""

import itertools
import math
import traceback
from datetime import datetime, timedelta, timezone

import pytest
from factories import RESET, SECRET, T0, empty_metric, identity, metric, weekly

from metreo.core.drift import DriftCategory, DriftFinding
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    SnapshotContractError,
    Source,
    WindowKind,
)
from metreo.core.staleness import Freshness, StalenessPolicy, evaluate_freshness


def test_series_differs_by_harness_account_group_and_window() -> None:
    """CA1."""
    identities = [
        identity(),
        identity(harness=Harness.CODEX_CLI),
        identity(account="a@example.com"),
        identity(limit_group="other"),
        weekly(),
    ]
    assert len({i.series_key for i in identities}) == len(identities)


def test_cycle_key_only_for_fixed_window_with_reset() -> None:
    """CA1."""
    first, second = identity(), identity(resets_at=RESET + timedelta(hours=5))
    assert first.series_key == second.series_key
    assert first.cycle_key != second.cycle_key
    assert identity(window_kind=WindowKind.ROLLING).cycle_key is None
    assert identity(window_kind=WindowKind.UNKNOWN).cycle_key is None
    assert identity(resets_at=None).cycle_key is None


@pytest.mark.parametrize(
    ("availability", "precision", "completeness", "blocking"),
    list(
        itertools.product(
            (Availability.AVAILABLE, Availability.UNAVAILABLE), Precision, Completeness, Blocking
        )
    ),
)
def test_attributes_are_orthogonal(availability, precision, completeness, blocking) -> None:
    """CA2."""
    built = metric(
        availability=availability,
        precision=precision,
        completeness=completeness,
        blocking=blocking,
    )
    policy = StalenessPolicy(timedelta(seconds=1))
    assert evaluate_freshness(built, policy, T0 + timedelta(hours=1)) is Freshness.STALE
    assert (built.availability, built.precision, built.completeness, built.blocking) == (
        availability,
        precision,
        completeness,
        blocking,
    )


@pytest.mark.parametrize("value", [0, 100, 33.5])
def test_percent_limits_are_accepted(value) -> None:
    """CA3."""
    assert metric(remaining_percent=value).remaining_percent == value


@pytest.mark.parametrize("value", [-0.1, 100.1, math.nan, math.inf, -math.inf, True, "50", 10**400])
def test_invalid_percent_is_rejected(value) -> None:
    """CA3."""
    with pytest.raises(SnapshotContractError):
        metric(remaining_percent=value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"remaining_percent": None, "observed_at": None},
        {"availability": Availability.WAITING},
        {"remaining_percent": None, "availability": Availability.UNAVAILABLE},
        {"observed_at": None},
    ],
)
def test_value_availability_and_observed_at_must_agree(overrides) -> None:
    """CA3."""
    with pytest.raises(SnapshotContractError):
        metric(**overrides)


def test_absent_value_stays_absent_and_blocking_is_not_inferred() -> None:
    """CA4."""
    assert empty_metric().remaining_percent is None
    assert metric(remaining_percent=0).blocking is Blocking.UNKNOWN


@pytest.mark.parametrize(
    "overrides",
    [
        {"account": "a@example.com"},
        {"account": "x" * 128},
        {"limit_group": "x" * 64},
        {"window": "90m", "window_duration": 5400},
        {"window": "1d", "window_duration": 86400},
        {"window": "7d", "window_duration": 604800},
        {"window": "rolling", "window_duration": None, "window_kind": WindowKind.ROLLING},
        {"window": "weekly", "window_duration": None},
        {"window": "monthly", "window_duration": None},
        {"window": "monthly", "window_duration": 2678400},
        {"window": "unknown", "window_duration": None, "window_kind": WindowKind.UNKNOWN},
    ],
)
def test_valid_identity(overrides) -> None:
    """CA5."""
    identity(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"harness": "claude_code"},
        {"account": ""},
        {"account": "x" * 129},
        {"account": "com espaço"},
        {"limit_group": ""},
        {"limit_group": None},
        {"limit_group": "x" * 65},
        {"limit_group": "a b"},
        {"window": "rolling", "window_duration": 60, "window_kind": WindowKind.ROLLING},
        # `monthly` aceita duração livre: só a regra de positividade rejeita estes
        {"window": "monthly", "window_duration": 0},
        {"window": "monthly", "window_duration": -1},
        {"window": ""},
        {"window": "05h"},
        {"window": "300m"},
        {"window": "10080m", "window_duration": 604800},
        {"window": "24h", "window_duration": 86400},
        {"window": "daily"},
        {"window_kind": "fixed"},
        {"window_duration": None},
        {"window_duration": 0},
        {"window_duration": -18000},
        {"window_duration": 3600},
        {"window": "rolling", "window_duration": None},
        {"window": "weekly", "window_duration": 604800},
        {"window": "unknown", "window_duration": 60},
    ],
)
def test_invalid_identity(overrides) -> None:
    """CA5."""
    with pytest.raises(SnapshotContractError):
        identity(**overrides)


def test_source_must_match_harness() -> None:
    """CA5."""
    with pytest.raises(SnapshotContractError):
        metric(source=Source.AGY_USAGE)


def test_dates_need_timezone_and_are_normalized() -> None:
    """CA6."""
    naive = datetime(2026, 12, 7, 15, 0)
    for build in (lambda: identity(resets_at=naive), lambda: metric(observed_at=naive)):
        with pytest.raises(SnapshotContractError):
            build()
    local = datetime(2026, 12, 7, 12, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-3)))
    observed = metric(observed_at=local).observed_at
    assert observed.utcoffset() == timedelta(0)
    assert (observed.hour, observed.microsecond) == (15, 123456)
    assert identity(resets_at=local).resets_at.microsecond == 0


def snapshot(**overrides) -> CollectorSnapshot:
    fields = {
        "harness": Harness.CLAUDE_CODE,
        "generation": 0,
        "status": CollectorStatus.OK,
        "status_at": T0,
        "metrics": (metric(),),
        "last_attempt_at": T0,
    }
    return CollectorSnapshot(**(fields | overrides))


BREAKING = DriftFinding(
    path=("a",), category=DriftCategory.MISSING, expected=("string",), found=None, count=1
)


@pytest.mark.parametrize(
    "overrides",
    [
        # CA7
        {"metrics": (metric(), metric(remaining_percent=1))},
        {"harness": Harness.CODEX_CLI},
        # CA27
        {"failure_reason": FailureReason.TIMEOUT},
        {"status": CollectorStatus.FAILED, "metrics": ()},
        {"generation": -1},
        {"status": CollectorStatus.DISABLED, "metrics": ()},
        {"status": CollectorStatus.ABSENT},
        {"status": CollectorStatus.DISABLED, "generation": 1},
        {"status": CollectorStatus.FAILED, "failure_reason": FailureReason.TIMEOUT},
        {"last_attempt_at": None},
        {"drift_findings": (BREAKING,)},
    ],
)
def test_invalid_snapshot(overrides) -> None:
    with pytest.raises(SnapshotContractError):
        snapshot(**overrides)


def test_breaking_findings_are_kept_outside_ok() -> None:
    """CA27."""
    kept = snapshot(status=CollectorStatus.WAITING, drift_findings=(BREAKING,))
    assert kept.drift_findings == (BREAKING,)


@pytest.mark.parametrize(
    "build",
    [
        lambda value: identity(account=value + " "),
        lambda value: identity(window=value),
        lambda value: identity(harness=value),
        lambda value: identity(resets_at=value),
        lambda value: metric(remaining_percent=value),
        lambda value: metric(blocking=value),
        lambda value: snapshot(generation=value),
        lambda value: snapshot(metrics=(value,)),
    ],
)
def test_traceback_does_not_leak_received_value(build) -> None:
    """CA20: construção direta."""
    with pytest.raises(SnapshotContractError) as caught:
        build(SECRET)
    assert SECRET not in "".join(traceback.format_exception(caught.value))
