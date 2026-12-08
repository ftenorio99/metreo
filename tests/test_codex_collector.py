"""Conversão da resposta do Codex app-server (SPEC-6, CA1 a CA8 e CA23)."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from codex_fake import (
    ACCOUNT_ID,
    RESET_5H,
    RESET_7D,
    SECRET,
    limit,
    rate_result,
    standard_limit,
    window,
)
from metreo.collectors import codex_cli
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

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
OBSERVED = T0 + timedelta(seconds=1)
PSEUDONYM = "acct-" + hashlib.sha256(ACCOUNT_ID.encode()).hexdigest()[:16]


def build(result, *, generation: int = 0):
    return codex_cli.build_result(
        result, attempted_at=T0, observed_at=OBSERVED, generation=generation
    )


def series(result) -> dict:
    return {(m.identity.limit_group, m.identity.window): m for m in result.metrics}


def only(limit_value, **overrides):
    """Resposta sem o mapa, só com `rateLimits`."""
    return rate_result(rateLimits=limit_value, rateLimitsByLimitId=None, **overrides)


def by_id(mapping, **overrides):
    return rate_result(rateLimitsByLimitId=mapping, **overrides)


def assert_failed(result, reason):
    assert result.status is CollectorStatus.FAILED
    assert result.failure_reason is reason


# CA1 -------------------------------------------------------------------------------------


def test_ca1_two_limits_give_four_series_and_ignore_rate_limits():
    other = limit(window(40, 300, RESET_5H + 60), window(5, 10080, RESET_7D), limit_id="extra")
    ignored = limit(window(99, 60, RESET_5H), None, limit_id="espelho")
    result = build(
        rate_result(
            rateLimits=ignored,
            rateLimitsByLimitId={
                "codex": standard_limit(25, 10),
                "extra": other,
            },
        )
    )

    assert result.status is CollectorStatus.OK
    assert result.complete_listing is False
    found = series(result)
    assert sorted(found) == [("codex", "5h"), ("codex", "7d"), ("extra", "5h"), ("extra", "7d")]
    five = found[("codex", "5h")]
    assert five.identity.harness is Harness.CODEX_CLI
    assert five.identity.window_kind is WindowKind.FIXED
    assert five.identity.window_duration == 300 * 60
    assert five.identity.resets_at == datetime.fromtimestamp(RESET_5H, UTC)
    assert five.identity.resets_at.tzinfo is UTC
    assert five.remaining_percent == 75.0
    assert found[("codex", "7d")].remaining_percent == 90.0
    assert found[("extra", "5h")].remaining_percent == 60.0
    for metric in result.metrics:
        assert metric.source is Source.CODEX_APP_SERVER
        assert metric.identity.account == PSEUDONYM
        assert metric.availability is Availability.AVAILABLE
        assert metric.observed_at == OBSERVED


# CA2 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["absent", None, {}])
def test_ca2_without_map_uses_rate_limits_with_limit_id(missing):
    result = rate_result(rateLimits=standard_limit())
    if missing == "absent":
        del result["rateLimitsByLimitId"]
    else:
        result["rateLimitsByLimitId"] = missing
    assert sorted(series(build(result))) == [("codex", "5h"), ("codex", "7d")]


@pytest.mark.parametrize("limit_id", ["absent", None, "inválido!", "x" * 65])
def test_ca2_missing_or_invalid_limit_id_uses_default(limit_id):
    value = standard_limit()
    if limit_id == "absent":
        del value["limitId"]
    else:
        value["limitId"] = limit_id
    assert {group for group, _ in series(build(only(value)))} == {"default"}


def test_ca2_key_of_64_is_accepted_and_65_discards_only_that_limit():
    result = build(by_id({"a" * 64: standard_limit(), "b" * 65: standard_limit(50, 50)}))
    assert {group for group, _ in series(result)} == {"a" * 64}


def test_ca2_all_keys_invalid_with_windows_fail_without_fallback():
    result = build(
        rate_result(
            rateLimits=standard_limit(),
            rateLimitsByLimitId={
                "x y": standard_limit(),
                "ç": standard_limit(),
            },
        )
    )
    assert_failed(result, FailureReason.INVALID_RESPONSE)


def test_ca2_map_of_64_keys_is_accepted_and_65_fails_even_without_windows():
    accepted = build(by_id({f"k{i}": standard_limit() for i in range(64)}))
    assert accepted.status is CollectorStatus.OK
    assert len(accepted.metrics) == 128

    assert_failed(
        build(by_id({f"k{i}": standard_limit() for i in range(65)})),
        FailureReason.INVALID_RESPONSE,
    )
    no_windows = {f"k{i}": limit(None, None, limit_id=None) for i in range(65)}
    assert_failed(build(by_id(no_windows)), FailureReason.INVALID_RESPONSE)


# CA3 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "name", "kind"),
    [
        (1440, "1d", WindowKind.FIXED),
        (60, "1h", WindowKind.FIXED),
        (90, "90m", WindowKind.FIXED),
        (300, "5h", WindowKind.FIXED),
        (10080, "7d", WindowKind.FIXED),
        (999_999_999, "999999999m", WindowKind.FIXED),
        (None, "unknown", WindowKind.UNKNOWN),
    ],
)
def test_ca3_window_names(minutes, name, kind):
    result = build(only(limit(window(10, minutes, RESET_5H), None)))
    (metric,) = result.metrics
    assert metric.identity.window == name
    assert metric.identity.window_kind is kind
    expected_duration = None if minutes is None else minutes * 60
    assert metric.identity.window_duration == expected_duration


@pytest.mark.parametrize("minutes", [0, -5, 1_000_000_000])
def test_ca3_omitted_durations(minutes):
    result = build(only(limit(window(10, minutes), window(10, 10080, RESET_7D))))
    assert sorted(series(result)) == [("codex", "7d")]


@pytest.mark.parametrize(
    ("length", "expected"),
    [(54, {"primary", "secondary"}), (55, {"primary"}), (57, set())],
)
def test_ca3_collision_suffixes(length, expected):
    group = "g" * length
    value = limit(window(10, 300, RESET_5H), window(20, 300, RESET_5H), limit_id=group)
    result = build(
        rate_result(
            rateLimitsByLimitId={
                group: value,
                "outro": standard_limit(),
            }
        )
    )
    suffixes = {
        m.identity.limit_group.rsplit(".", 1)[1]
        for m in result.metrics
        if m.identity.limit_group.startswith(group)
    }
    assert suffixes == expected


def test_ca3_series_that_still_repeats_is_omitted_everywhere():
    collided = limit(window(10, 300, RESET_5H), window(20, 300, RESET_5H))
    clash = limit(window(30, 300, RESET_5H), None)
    result = build(by_id({"a": collided, "a.primary": clash, "b": standard_limit()}))
    assert sorted(series(result)) == [("a.secondary", "5h"), ("b", "5h"), ("b", "7d")]


def test_ca3_collision_is_decided_before_reset_omission():
    value = limit(window(10, 300, RESET_5H), window(20, 300, 0))
    assert sorted(series(build(only(value)))) == [("codex.primary", "5h")]


def test_ca3_two_null_durations_collide_on_unknown():
    value = limit(window(10, None, None), window(20, None, None))
    assert sorted(series(build(only(value)))) == [
        ("codex.primary", "unknown"),
        ("codex.secondary", "unknown"),
    ]


# CA4 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("used", "remaining"), [(0, 100.0), (100, 0.0), (50.5, 49.5)])
def test_ca4_used_percent_in_range(used, remaining):
    (metric,) = build(only(limit(window(used), None))).metrics
    assert metric.remaining_percent == remaining
    assert metric.availability is Availability.AVAILABLE
    assert metric.observed_at == OBSERVED


@pytest.mark.parametrize("used", [-1, 101, 100.0000001, -0.0000001])
def test_ca4_used_percent_out_of_range_has_no_value(used):
    value = limit(window(used), window(10, 10080, RESET_7D))
    found = series(build(only(value)))
    metric = found[("codex", "5h")]
    assert metric.remaining_percent is None
    assert metric.availability is Availability.UNAVAILABLE
    assert metric.observed_at is None


def test_ca4_resets_at_null_stays_absent():
    (metric,) = build(only(limit(window(10, 300, None), None))).metrics
    assert metric.identity.resets_at is None


@pytest.mark.parametrize("resets", [0, -1, 10**20])
def test_ca4_invalid_resets_at_omits_the_series(resets):
    value = limit(window(10, 300, resets), window(10, 10080, RESET_7D))
    assert sorted(series(build(only(value)))) == [("codex", "7d")]


# CA5 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("allowed", "blocking"),
    [(False, Blocking.BLOCKED), (True, Blocking.FREE), (None, Blocking.UNKNOWN)],
)
def test_ca5_ordinary_usage_allowed(allowed, blocking):
    result = build(rate_result(ordinaryUsageAllowed=allowed))
    assert {m.blocking for m in result.metrics} == {blocking}


def test_ca5_absent_ordinary_usage_is_unknown_and_never_inferred():
    result = rate_result(rateLimitsByLimitId={"codex": standard_limit(100, 100)})
    del result["ordinaryUsageAllowed"]
    built = build(result)
    assert {m.blocking for m in built.metrics} == {Blocking.UNKNOWN}
    assert {m.remaining_percent for m in built.metrics} == {0.0}


# CA6 -------------------------------------------------------------------------------------


def test_ca6_more_than_64_keys_without_windows_fail_before_waiting():
    mapping = {f"k{i}": limit(None, None) for i in range(65)}
    assert_failed(build(by_id(mapping)), FailureReason.INVALID_RESPONSE)


def test_ca6_no_windows_is_waiting():
    result = build(only(limit(None, None)))
    assert result.status is CollectorStatus.WAITING
    assert result.metrics == ()


@pytest.mark.parametrize(
    "value",
    [
        limit(window(10, 0), window(10, -1)),
        limit(window(10, 300, 0), window(10, 10080, -5)),
    ],
    ids=["duração", "resetsAt"],
)
def test_ca6_windows_present_and_all_omitted_fail(value):
    assert_failed(build(only(value)), FailureReason.INVALID_RESPONSE)


def test_ca6_all_keys_invalid_fail():
    assert_failed(build(by_id({"x y": standard_limit()})), FailureReason.INVALID_RESPONSE)


def test_ca6_series_without_value_and_without_blocking_fail():
    value = limit(window(150), window(-3, 10080, RESET_7D))
    assert_failed(build(only(value, ordinaryUsageAllowed=None)), FailureReason.INVALID_RESPONSE)


def test_ca6_series_without_value_but_with_blocking_are_ok():
    value = limit(window(150), None)
    result = build(only(value, ordinaryUsageAllowed=False))
    assert result.status is CollectorStatus.OK
    assert result.metrics[0].blocking is Blocking.BLOCKED


def test_ca6_unknown_field_warns_only_in_ok_and_merge_keeps_previous_findings():
    ok = build(rate_result(campoNovo=1))
    assert ok.status is CollectorStatus.OK
    assert [f.category for f in ok.drift_findings] == [DriftCategory.UNKNOWN_FIELDS]

    waiting = build(only(limit(None, None), campoNovo=1))
    failed = build(only(limit(window(10, 0), None), campoNovo=1))
    assert waiting.status is CollectorStatus.WAITING and waiting.drift_findings == ()
    assert failed.failure_reason is FailureReason.INVALID_RESPONSE
    assert failed.drift_findings == ()

    previous = merge_snapshot(None, ok, T0)
    for later in (waiting, failed):
        merged = merge_snapshot(previous, later, T0 + timedelta(seconds=5))
        assert merged.drift_findings == ok.drift_findings


@pytest.mark.parametrize(
    "result",
    [
        rate_result(),
        only(limit(None, None)),
        only(limit(window(10, 0), None)),
        only(limit(window(150), None), ordinaryUsageAllowed=None),
        only(limit(window(150), None), ordinaryUsageAllowed=False),
        rate_result(rateLimits=None),
    ],
)
def test_ca6_every_result_is_accepted_by_merge(result):
    built = build(result)
    merge_snapshot(None, built, T0)


# CA7 -------------------------------------------------------------------------------------


def drift(result):
    built = build(result)
    assert_failed(built, FailureReason.SCHEMA_DRIFT)
    return {(f.path, f.category) for f in built.drift_findings}


def test_ca7_missing_used_field():
    result = rate_result()
    del result["rateLimits"]
    assert (("rateLimits",), DriftCategory.MISSING) in drift(result)


def test_ca7_wrong_type_and_null_not_allowed():
    value = standard_limit()
    value["primary"]["usedPercent"] = "25"
    assert (
        ("rateLimitsByLimitId", "*", "primary", "usedPercent"),
        DriftCategory.WRONG_TYPE,
    ) in drift(by_id({"codex": value}))
    assert (("rateLimits",), DriftCategory.NULL_NOT_ALLOWED) in drift(rate_result(rateLimits=None))


@pytest.mark.parametrize("used", [float("nan"), float("inf"), json.loads("1e400")])
def test_ca7_non_finite_used_percent_is_drift(used):
    value = standard_limit()
    value["primary"]["usedPercent"] = used
    findings = build(by_id({"codex": value})).drift_findings
    assert [(f.category, f.found) for f in findings] == [(DriftCategory.WRONG_TYPE, "non_finite")]


def test_ca7_numeric_account_id_is_drift():
    assert (("accountId",), DriftCategory.WRONG_TYPE) in drift(rate_result(accountId=123))


def test_ca7_unused_fields_never_produce_findings():
    value = standard_limit()
    value["credits"] = "texto"
    value["planType"] = {"x": 1}
    value["individualLimit"] = [1]
    result = build(
        rate_result(
            rateLimitsByLimitId={"codex": value},
            rateLimitUpsell=[1, 2],
            rateLimitResetCredits="x",
        )
    )
    assert result.status is CollectorStatus.OK
    assert result.drift_findings == ()


def test_ca7_secret_never_appears_in_findings():
    value = standard_limit()
    value["primary"]["usedPercent"] = SECRET
    result = build(
        rate_result(
            rateLimitsByLimitId={SECRET: value},
            **{SECRET: SECRET},
            accountId=SECRET,
        )
    )
    assert result.status is CollectorStatus.FAILED
    assert SECRET not in repr(result.drift_findings)
    assert SECRET not in repr(result)


# CA8 -------------------------------------------------------------------------------------


def test_ca8_pseudonym_rule():
    assert codex_cli.account_pseudonym(ACCOUNT_ID) == PSEUDONYM
    assert codex_cli.account_pseudonym("\ud800").startswith("acct-")
    assert len(codex_cli.account_pseudonym("\ud800")) == 21


def test_ca8_same_account_same_series_and_other_account_new_series():
    first = build(rate_result())
    again = build(rate_result())
    assert [m.identity.series_key for m in first.metrics] == [
        m.identity.series_key for m in again.metrics
    ]
    other = build(rate_result(accountId="outra-conta"))
    merged = merge_snapshot(merge_snapshot(None, first, T0), other, T0 + timedelta(seconds=60))
    old = [m for m in merged.metrics if m.identity.account == PSEUDONYM]
    new = [m for m in merged.metrics if m.identity.account != PSEUDONYM]
    assert len(old) == 2 and len(new) == 2
    assert {m.availability for m in old} == {Availability.UNAVAILABLE}
    assert {m.remaining_percent for m in old} == {75.0, 90.0}


@pytest.mark.parametrize("account_id", [None, "absent", ""])
def test_ca8_without_account_id_account_is_absent(account_id):
    result = rate_result(accountId=account_id)
    if account_id == "absent":
        del result["accountId"]
    assert {m.identity.account for m in build(result).metrics} == {None}


def test_ca8_lone_surrogate_account_id_gives_pseudonym():
    result = build(rate_result(accountId=json.loads('"\\ud800"')))
    assert result.status is CollectorStatus.OK
    assert all(m.identity.account.startswith("acct-") for m in result.metrics)


def test_ca8_account_id_is_never_in_the_result():
    assert ACCOUNT_ID not in repr(build(rate_result()))


# CA23 ------------------------------------------------------------------------------------


def test_ca23_codex_staleness_is_180_seconds_and_decided():
    assert DEFAULT_POLICIES[Harness.CODEX_CLI].max_age == timedelta(seconds=180)
    from pathlib import Path

    import metreo.core.staleness as staleness

    comment = Path(staleness.__file__).read_text(encoding="utf-8")
    assert "Para o Codex CLI, 180 s\n# foi decidido na SPEC-6" in comment
    assert "Codex" not in comment.split("PROVISÓRIO")[1].split("\n")[0]
