"""Atualidade calculada na leitura."""

from datetime import timedelta

import pytest
from factories import RESET, T0, at, empty_metric, identity, metric

from metreo.core.snapshot import Harness, SnapshotContractError, WindowKind
from metreo.core.staleness import (
    DEFAULT_POLICIES,
    Freshness,
    StalenessPolicy,
    evaluate_freshness,
)


@pytest.mark.parametrize("harness", Harness)
def test_provisional_default_is_180_seconds(harness) -> None:
    """CA16."""
    built = metric()
    policy = DEFAULT_POLICIES[harness]
    assert evaluate_freshness(built, policy, at(180)) is Freshness.CURRENT
    assert evaluate_freshness(built, policy, at(180.000001)) is Freshness.STALE


def test_override_affects_only_one_collector() -> None:
    """CA16."""
    policies = {**DEFAULT_POLICIES, Harness.CODEX_CLI: StalenessPolicy(timedelta(seconds=600))}
    assert evaluate_freshness(metric(), policies[Harness.CODEX_CLI], at(300)) is Freshness.CURRENT
    for harness in set(Harness) - {Harness.CODEX_CLI}:
        assert evaluate_freshness(metric(), policies[harness], at(300)) is Freshness.STALE
    assert DEFAULT_POLICIES[Harness.CODEX_CLI].max_age == timedelta(seconds=180)


@pytest.mark.parametrize("max_age", [None, timedelta(0), timedelta(seconds=-1), 180])
def test_invalid_max_age(max_age) -> None:
    """CA16."""
    with pytest.raises(SnapshotContractError):
        StalenessPolicy(max_age)


@pytest.mark.parametrize("kind", WindowKind)
def test_reset_instant_is_stale(kind) -> None:
    """CA17."""
    policy = StalenessPolicy(timedelta(days=1))
    built = metric(identity=identity(window_kind=kind))
    assert evaluate_freshness(built, policy, RESET - timedelta(microseconds=1)) is Freshness.CURRENT
    assert evaluate_freshness(built, policy, RESET) is Freshness.STALE


def test_observation_from_the_future_is_stale() -> None:
    """CA17."""
    built = metric(observed_at=at(1))
    assert evaluate_freshness(built, DEFAULT_POLICIES[Harness.CLAUDE_CODE], T0) is Freshness.STALE


def test_metric_without_value_has_no_freshness() -> None:
    """CA17."""
    policy = DEFAULT_POLICIES[Harness.CLAUDE_CODE]
    assert evaluate_freshness(empty_metric(), policy, T0) is None
