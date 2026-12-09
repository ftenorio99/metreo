"""Conversão e validação da saída do Antigravity (SPEC-7)."""

import math
from datetime import UTC, datetime

import pytest

from metreo.collectors.antigravity import build_result
from metreo.core.snapshot import CollectorStatus, FailureReason, Source, WindowKind

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def response(groups=None):
    return {
        "status": "SUCCESS",
        "command": {
            "data": {
                "groups": groups
                if groups is not None
                else [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-pro",
                                "window": "5h",
                                "remaining_fraction": 0.25,
                                "reset_time": "2026-01-01T03:00:00-02:00",
                            },
                            {"id": "gemini-pro", "window": "weekly", "remaining_fraction": 1},
                        ],
                    },
                    {
                        "name": "Claude",
                        "buckets": [
                            {"id": "3p-claude", "window": "2h", "remaining_fraction": 0.5},
                        ],
                    },
                    {
                        "name": "Other / Group",
                        "buckets": [
                            {"id": "x", "window": "monthly-ish", "remaining_fraction": 0.75},
                        ],
                    },
                ]
            }
        },
    }


def convert(body):
    return build_result(body, attempted_at=T0, observed_at=T0, generation=0)


def test_maps_all_groups_windows_and_resets():
    result = convert(response())
    assert result.status is CollectorStatus.OK
    assert result.complete_listing is False
    metrics = {m.identity.limit_group + "/" + m.identity.window: m for m in result.metrics}
    assert set(metrics) == {
        "gemini-gemini-models/5h",
        "gemini-gemini-models/7d",
        "claude-agy-claude/2h",
        "agy-other-group/unknown",
    }
    five = metrics["gemini-gemini-models/5h"]
    assert five.remaining_percent == 25
    assert five.identity.window_kind is WindowKind.FIXED
    assert five.identity.resets_at == datetime(2026, 1, 1, 5, tzinfo=UTC)
    assert five.identity.account is None and five.source is Source.AGY_USAGE
    assert five.identity.window_duration == 18000
    assert metrics["gemini-gemini-models/7d"].identity.window_duration == 604800
    assert metrics["agy-other-group/unknown"].identity.window_kind is WindowKind.UNKNOWN


@pytest.mark.parametrize("value, expected", [(0, 0), (1, 100), (0.1234567, 12.34567)])
def test_fraction_edges(value, expected):
    body = response(
        [
            {
                "name": "G",
                "buckets": [{"id": "gemini-x", "window": "5h", "remaining_fraction": value}],
            }
        ]
    )
    metric = convert(body).metrics[0]
    assert metric.remaining_percent == expected


@pytest.mark.parametrize("value", [-0.1, 1.1])
def test_out_of_range_fraction_becomes_unavailable(value):
    body = response(
        [{"name": "G", "buckets": [{"id": "x", "window": "5h", "remaining_fraction": value}]}]
    )
    result = convert(body)
    assert result.status is CollectorStatus.OK
    assert result.metrics[0].remaining_percent is None


@pytest.mark.parametrize("value", [True, math.nan, math.inf, -math.inf])
def test_invalid_fraction_fails(value):
    body = response(
        [{"name": "G", "buckets": [{"id": "x", "window": "5h", "remaining_fraction": value}]}]
    )
    result = convert(body)
    assert result.status is CollectorStatus.FAILED
    assert result.failure_reason is FailureReason.SCHEMA_DRIFT


def test_unknown_fields_warn_and_missing_fields_break_without_echoing_input():
    body = response()
    body["password-synthetic-secret"] = "synthetic-secret"
    result = convert(body)
    assert result.status is CollectorStatus.OK
    assert result.drift_findings and "synthetic-secret" not in repr(result.drift_findings)
    bad = response()
    del bad["status"]
    failed = convert(bad)
    assert failed.status is CollectorStatus.FAILED
    assert failed.failure_reason is FailureReason.SCHEMA_DRIFT
    assert "password-synthetic-secret" not in repr(failed.drift_findings)


def test_duplicate_windows_and_invalid_window_fail():
    duplicate = response(
        [
            {
                "name": "G",
                "buckets": [
                    {"id": "x", "window": "5h", "remaining_fraction": 1},
                    {"id": "y", "window": "5h", "remaining_fraction": 0},
                ],
            }
        ]
    )
    assert convert(duplicate).failure_reason is FailureReason.INVALID_RESPONSE
    invalid = response(
        [{"name": "G", "buckets": [{"id": "x", "window": "", "remaining_fraction": 1}]}]
    )
    assert convert(invalid).failure_reason is FailureReason.INVALID_RESPONSE


def test_empty_and_non_success():
    assert convert(response([])).status is CollectorStatus.WAITING
    body = response()
    body["status"] = "ERROR"
    assert convert(body).failure_reason is FailureReason.PROCESS_ERROR


def test_group_classification_collisions_and_limits():
    both = response(
        [
            {
                "name": "Mixed",
                "buckets": [
                    {"id": "3p-x", "window": "5h", "remaining_fraction": 1},
                    {"id": "gemini-x", "window": "2h", "remaining_fraction": 1},
                ],
            }
        ]
    )
    # The two buckets have distinct windows and gemini precedence applies to their group.
    result = convert(both)
    assert result.status is CollectorStatus.OK
    assert {m.identity.limit_group for m in result.metrics} == {"gemini-mixed"}

    colliding = response(
        [
            {"name": "A B", "buckets": [{"id": "x", "window": "5h", "remaining_fraction": 1}]},
            {"name": "A/B", "buckets": [{"id": "y", "window": "2h", "remaining_fraction": 1}]},
        ]
    )
    assert convert(colliding).failure_reason is FailureReason.INVALID_RESPONSE

    accepted = response(
        [
            {
                "name": f"Group {index}",
                "buckets": [{"id": "x", "window": "5h", "remaining_fraction": 1}],
            }
            for index in range(64)
        ]
    )
    assert convert(accepted).status is CollectorStatus.OK
    accepted["command"]["data"]["groups"].append(
        {"name": "Extra", "buckets": [{"id": "x", "window": "5h", "remaining_fraction": 1}]}
    )
    assert convert(accepted).failure_reason is FailureReason.INVALID_RESPONSE


def test_reset_sentinel_naive_and_invalid_resets():
    def one(reset):
        bucket = {"id": "x", "window": "5h", "remaining_fraction": 0.5}
        if reset is not ...:
            bucket["reset_time"] = reset
        return convert(response([{"name": "G", "buckets": [bucket]}]))

    for reset in (..., None, "1970-01-01T00:00:00Z"):
        assert one(reset).metrics[0].identity.resets_at is None
    result = one("2026-01-01T01:02:03.987654+03:00")
    assert result.metrics[0].identity.resets_at == datetime(2025, 12, 31, 22, 2, 3, tzinfo=UTC)
    mixed = response(
        [
            {
                "name": "G",
                "buckets": [
                    {"id": "x", "window": "5h", "remaining_fraction": 1, "reset_time": "invalid"},
                    {"id": "y", "window": "2h", "remaining_fraction": 1},
                ],
            }
        ]
    )
    assert len(convert(mixed).metrics) == 1


def test_mapping_contract_all_metrics_have_native_metadata():
    result = convert(response())
    for metric in result.metrics:
        assert metric.identity.harness.value == "antigravity"
        assert metric.identity.account is None
        assert metric.precision.value == "native"
        assert metric.completeness.value == "complete"
        assert metric.source is Source.AGY_USAGE
        assert metric.blocking.value == "unknown"
        if metric.remaining_percent is not None:
            assert metric.observed_at == T0
        else:
            assert metric.observed_at is None


def test_bucket_limit_and_empty_or_long_slug_rejected():
    exactly_limit = response(
        [
            {
                "name": "Group",
                "buckets": [
                    {"id": f"x-{i}", "window": f"{i + 1}d", "remaining_fraction": 1}
                    for i in range(64)
                ],
            }
        ]
    )
    assert convert(exactly_limit).status is CollectorStatus.OK
    too_many = response(
        [
            {
                "name": "Group",
                "buckets": [
                    {"id": f"x-{i}", "window": f"{i + 1}d", "remaining_fraction": 1}
                    for i in range(65)
                ],
            }
        ]
    )
    assert convert(too_many).failure_reason is FailureReason.INVALID_RESPONSE
    for name in (" !!! ", "a" * 70):
        body = response(
            [{"name": name, "buckets": [{"id": "x", "window": "5h", "remaining_fraction": 1}]}]
        )
        assert convert(body).failure_reason is FailureReason.INVALID_RESPONSE


def test_invalid_reset_omits_only_affected_series_and_all_invalid_fails():
    groups = [
        {
            "name": "G",
            "buckets": [
                {
                    "id": "x",
                    "window": "5h",
                    "remaining_fraction": 1,
                    "reset_time": "2025-01-01T00:00:00",
                },
                {"id": "y", "window": "2h", "remaining_fraction": 1},
            ],
        }
    ]
    assert len(convert(response(groups)).metrics) == 1
    all_bad = response(
        [
            {
                "name": "G",
                "buckets": [
                    {
                        "id": "x",
                        "window": "5h",
                        "remaining_fraction": 1,
                        "reset_time": "9999-12-31T23:59:59-23:00",
                    }
                ],
            }
        ]
    )
    assert convert(all_bad).failure_reason is FailureReason.INVALID_RESPONSE


def test_nested_unknown_and_wrong_types_are_schema_drift_without_echoing_values():
    body = response()
    body["command"]["data"]["groups"][0]["unexpected-secret"] = "secret-value"
    result = convert(body)
    assert result.status is CollectorStatus.OK
    assert "unexpected-secret" not in repr(result.drift_findings)
    assert "secret-value" not in repr(result.drift_findings)
    bad = response()
    bad["command"]["data"]["groups"][0]["buckets"][0]["remaining_fraction"] = "secret-value"
    failed = convert(bad)
    assert failed.failure_reason is FailureReason.SCHEMA_DRIFT
    assert "secret-value" not in repr(failed.drift_findings)
    missing = response()
    del missing["command"]["data"]["groups"][0]["buckets"][0]["id"]
    broken = convert(missing)
    assert broken.failure_reason is FailureReason.SCHEMA_DRIFT
    assert "gemini-pro" not in repr(broken.drift_findings)
