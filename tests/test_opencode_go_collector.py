"""Conversão da resposta e resolução da chave do OpenCode Go (SPEC-8, CA1 a CA5 e CA21)."""

import copy
from datetime import UTC, datetime, timedelta

import pytest

from metreo.collectors import opencode_go, secret_store
from metreo.collectors.opencode_go import KeyProblem, KeySource, build_result, resolve_key
from metreo.core.drift import DriftCategory
from metreo.core.merge import merge_snapshot
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    FailureReason,
    Harness,
    Source,
    WindowKind,
)
from metreo.core.staleness import DEFAULT_POLICIES
from opencode_fakes import SAMPLE, SENTINEL

T0 = datetime(2026, 12, 4, 17, 27, 23, tzinfo=UTC)
OBSERVED = T0 + timedelta(seconds=1)


def convert(body: object):
    result = build_result(body, attempted_at=T0, observed_at=OBSERVED, generation=0)
    merge_snapshot(None, result, OBSERVED)  # todo resultado é aceito pela combinação
    return result


def body_with(**windows: object) -> dict:
    return {"usage": windows}


def window(percent: object = 50, resets_at: object = "2026-12-07T00:00:00.000Z", **extra) -> dict:
    return {"status": "ok", "percent": percent, "resetsAt": resets_at, **extra}


def by_window(result) -> dict:
    return {metric.identity.window: metric for metric in result.metrics}


# CA1 -------------------------------------------------------------------------------------


def test_ca1_sample_from_the_baseline():
    result = convert(SAMPLE)
    assert result.status is CollectorStatus.OK
    assert result.complete_listing is False
    assert result.drift_findings == ()
    metrics = by_window(result)
    assert set(metrics) == {"5h", "7d", "monthly"}
    expected = {
        "5h": (WindowKind.ROLLING, 18_000, 4, datetime(2026, 12, 4, 20, 0, 1, tzinfo=UTC)),
        "7d": (WindowKind.FIXED, 604_800, 5, datetime(2026, 12, 7, tzinfo=UTC)),
        "monthly": (WindowKind.FIXED, None, 34, datetime(2026, 12, 17, 18, 13, 31, tzinfo=UTC)),
    }
    for name, (kind, duration, remaining, resets_at) in expected.items():
        metric = metrics[name]
        identity = metric.identity
        assert identity.harness is Harness.OPENCODE_GO
        assert identity.account is None
        assert identity.limit_group == "default"
        assert identity.window_kind is kind
        assert identity.window_duration == duration
        assert identity.resets_at == resets_at
        assert metric.remaining_percent == remaining
        assert metric.source is Source.OPENCODE_GO_API
        assert metric.blocking is Blocking.UNKNOWN
        assert metric.availability is Availability.AVAILABLE
        assert metric.observed_at == OBSERVED


def test_ca1_resets_at_is_truncated_to_seconds_in_utc():
    result = convert(body_with(weekly=window(resets_at="2026-12-07T03:00:00.999-03:00")))
    assert by_window(result)["7d"].identity.resets_at == datetime(2026, 12, 7, 6, tzinfo=UTC)


# CA2 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("percent", "remaining"), [(0, 100), (100, 0), (50.5, 49.5), (96, 4)])
def test_ca2_percent_in_range(percent, remaining):
    metric = by_window(convert(body_with(weekly=window(percent))))["7d"]
    assert metric.remaining_percent == remaining
    assert metric.availability is Availability.AVAILABLE


@pytest.mark.parametrize("percent", [-1, 101, 100.0000001, -0.0000001])
def test_ca2_percent_out_of_range_has_no_value(percent):
    result = convert(body_with(weekly=window(percent), rolling=window(10)))
    metric = by_window(result)["7d"]
    assert metric.remaining_percent is None
    assert metric.availability is Availability.UNAVAILABLE
    assert metric.observed_at is None
    assert result.status is CollectorStatus.OK


def test_ca2_resets_at_null_or_missing():
    missing = {"status": "ok", "percent": 10}
    for source in (window(resets_at=None), missing):
        metric = by_window(convert(body_with(weekly=source)))["7d"]
        assert metric.identity.resets_at is None


@pytest.mark.parametrize(
    "resets_at", ["amanhã", "2026-12-04T20:00:01", "9999-12-31T23:59:59-23:59"]
)
def test_ca2_invalid_resets_at_omits_the_series(resets_at):
    result = convert(body_with(weekly=window(resets_at=resets_at), rolling=window(10)))
    assert set(by_window(result)) == {"5h"}


# CA3 -------------------------------------------------------------------------------------


def test_ca3_waiting_without_windows():
    for body in (body_with(), body_with(rolling=None, weekly=None, monthly=None)):
        result = convert(body)
        assert result.status is CollectorStatus.WAITING
        assert result.metrics == ()


def test_ca3_all_windows_omitted_is_invalid_response():
    bad = "amanhã"
    result = convert(
        body_with(
            rolling=window(resets_at=bad),
            weekly=window(resets_at=bad),
            monthly=window(resets_at=bad),
        )
    )
    assert result.status is CollectorStatus.FAILED
    assert result.failure_reason is FailureReason.INVALID_RESPONSE


def test_ca3_no_series_with_value_is_invalid_response():
    result = convert(body_with(rolling=window(101), weekly=window(-1), monthly=window(200)))
    assert result.failure_reason is FailureReason.INVALID_RESPONSE


def test_ca3_one_valid_window_is_ok():
    result = convert(body_with(rolling=window(10), weekly=window(101), monthly=window(-1)))
    assert result.status is CollectorStatus.OK
    assert [m.has_value for m in result.metrics].count(True) == 1


# CA4 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"usage": []},
        {"usage": None},
        body_with(weekly={"status": "ok", "resetsAt": None}),
        body_with(weekly=window("50")),
        body_with(weekly=window(None)),
        body_with(weekly=window(resets_at=1796601600)),
        body_with(weekly=window(float("nan"))),
        body_with(weekly=window(float("inf"))),
        body_with(weekly=window(1e400)),
        body_with(weekly=window(True)),
    ],
    ids=[
        "sem-usage",
        "usage-lista",
        "usage-nulo",
        "percent-ausente",
        "percent-texto",
        "percent-nulo",
        "resetsAt-numero",
        "nan",
        "infinito",
        "1e400",
        "percent-booleano",
    ],
)
def test_ca4_breaking_drift(body):
    result = convert(body)
    assert result.status is CollectorStatus.FAILED
    assert result.failure_reason is FailureReason.SCHEMA_DRIFT
    assert result.drift_findings
    assert any(finding.category.is_breaking for finding in result.drift_findings)


def test_ca4_new_fields_are_warnings_without_new_series():
    body = copy.deepcopy(SAMPLE)
    body["plan"] = "go"
    body["usage"]["daily"] = window(1)
    body["usage"]["weekly"]["limit"] = 100
    result = convert(body)
    assert result.status is CollectorStatus.OK
    assert set(by_window(result)) == {"5h", "7d", "monthly"}
    paths = {(finding.path, finding.category) for finding in result.drift_findings}
    assert paths == {
        ((), DriftCategory.UNKNOWN_FIELDS),
        (("usage",), DriftCategory.UNKNOWN_FIELDS),
        (("usage", "weekly"), DriftCategory.UNKNOWN_FIELDS),
    }


@pytest.mark.parametrize("status", [None, 1, [], {}, "limited", True])
def test_ca4_status_of_any_type_is_ignored(status):
    result = convert(body_with(weekly=window(status=status)))
    assert result.status is CollectorStatus.OK
    assert result.drift_findings == ()
    assert by_window(result)["7d"].blocking is Blocking.UNKNOWN


def test_ca4_waiting_drops_warnings_and_snapshot_keeps_the_previous():
    with_warning = copy.deepcopy(SAMPLE)
    with_warning["novo"] = 1
    first = build_result(with_warning, attempted_at=T0, observed_at=OBSERVED, generation=0)
    snapshot = merge_snapshot(None, first, OBSERVED)
    assert snapshot.drift_findings

    later = T0 + timedelta(minutes=1)
    waiting = build_result(
        {"usage": {}, "novo": 1},
        attempted_at=later,
        observed_at=later,
        generation=snapshot.generation,
    )
    assert waiting.status is CollectorStatus.WAITING and waiting.drift_findings == ()
    assert merge_snapshot(snapshot, waiting, later).drift_findings == snapshot.drift_findings


def test_ca4_findings_never_carry_source_values():
    body = body_with(weekly=window(SENTINEL), **{SENTINEL: window(1)})
    result = convert(body)
    assert SENTINEL not in repr(result.drift_findings)


# CA5 -------------------------------------------------------------------------------------


def lookup_returning(value: str | None, calls: list | None = None):
    def lookup(attributes, *, environ):
        if calls is not None:
            calls.append(tuple(attributes))
        return value

    return lookup


def lookup_raising(error: type[Exception]):
    def lookup(attributes, *, environ):
        raise error("falso")

    return lookup


def test_ca5_valid_variable_wins_without_consulting_the_store():
    calls: list = []
    resolution = resolve_key(
        {opencode_go.ENV_VAR: "chave-da-variavel"}, lookup=lookup_returning("cofre", calls)
    )
    assert (resolution.key, resolution.source, resolution.problem) == (
        "chave-da-variavel",
        KeySource.VARIABLE,
        None,
    )
    assert calls == []


@pytest.mark.parametrize("value", ["com espaço", "linha\n", "a" * 4097, "acentuação"])
def test_ca5_invalid_variable_does_not_fall_back(value):
    calls: list = []
    resolution = resolve_key({opencode_go.ENV_VAR: value}, lookup=lookup_returning("ok", calls))
    assert (resolution.key, resolution.source, resolution.problem) == (
        None,
        KeySource.VARIABLE,
        KeyProblem.INVALID,
    )
    assert calls == []


def test_ca5_empty_variable_consults_the_store():
    calls: list = []
    resolution = resolve_key({opencode_go.ENV_VAR: ""}, lookup=lookup_returning("doCofre", calls))
    assert (resolution.key, resolution.source) == ("doCofre", KeySource.STORE)
    assert calls == [("application", "metreo", "provider", "opencode-go")]


@pytest.mark.parametrize(
    ("lookup", "problem"),
    [
        (lookup_raising(secret_store.SecretStoreUnavailable), KeyProblem.STORE_UNAVAILABLE),
        (lookup_raising(secret_store.SecretStoreError), KeyProblem.STORE_UNAVAILABLE),
        (lookup_raising(secret_store.SecretTooLarge), KeyProblem.INVALID),
        (lookup_returning(None), KeyProblem.MISSING),
        (lookup_returning("com espaço"), KeyProblem.INVALID),
    ],
)
def test_ca5_store_problems(lookup, problem):
    resolution = resolve_key({}, lookup=lookup)
    assert (resolution.key, resolution.source, resolution.problem) == (
        None,
        KeySource.STORE,
        problem,
    )


def test_ca5_opencode_api_key_alone_is_missing():
    resolution = resolve_key({"OPENCODE_API_KEY": "abc"}, lookup=lookup_returning(None))
    assert resolution.problem is KeyProblem.MISSING


def test_ca5_key_length_borders():
    assert opencode_go.valid_key("a")
    assert opencode_go.valid_key("~" * 4096)
    assert not opencode_go.valid_key("")
    assert not opencode_go.valid_key("a" * 4097)
    assert not opencode_go.valid_key("a\tb")
    assert not opencode_go.valid_key("a\x7f")


def test_ca5_resolution_repr_hides_the_key():
    resolution = resolve_key({opencode_go.ENV_VAR: SENTINEL})
    assert resolution.key == SENTINEL
    assert SENTINEL not in repr(resolution)


# CA21 ------------------------------------------------------------------------------------


def test_ca21_staleness_is_180_seconds():
    assert DEFAULT_POLICIES[Harness.OPENCODE_GO].max_age == timedelta(seconds=180)
