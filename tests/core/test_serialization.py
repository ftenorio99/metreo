"""Forma serializada, forma de exibição e erros de desserialização."""

import copy
import json
import traceback

import pytest
from factories import SECRET, at, empty_metric, metric, result, weekly

from metreo.core.drift import DriftCategory, DriftFinding
from metreo.core.merge import merge_snapshot
from metreo.core.serialization import from_dict, to_dict, to_display_dict
from metreo.core.snapshot import (
    Blocking,
    CollectorStatus,
    FailureReason,
    SnapshotContractError,
)
from metreo.core.staleness import DEFAULT_POLICIES

FINDING = DriftFinding(
    path=("rate_limits", "*", "[]"),
    category=DriftCategory.WRONG_TYPE,
    expected=("integer", "number"),
    found="string",
    count=3,
)


def full_snapshot():
    metrics = (
        metric(remaining_percent=0, observed_at=at(0.123456)),
        empty_metric(identity=weekly(account="a@example.com", resets_at=None)),
    )
    return merge_snapshot(None, result(seconds=0.5, metrics=metrics), at(1))


def broken_snapshot():
    failure = result(
        CollectorStatus.FAILED,
        2,
        failure_reason=FailureReason.SCHEMA_DRIFT,
        drift_findings=(FINDING,),
    )
    return merge_snapshot(full_snapshot(), failure, at(3))


def disabled_snapshot():
    return merge_snapshot(None, result(CollectorStatus.DISABLED), at(1))


@pytest.mark.parametrize("build", [full_snapshot, broken_snapshot, disabled_snapshot])
def test_round_trip(build) -> None:
    """CA18 e CA23."""
    snapshot = build()
    assert from_dict(json.loads(json.dumps(to_dict(snapshot)))) == snapshot


def test_serialized_keys_and_formats() -> None:
    """CA18 e CA4."""
    data = to_dict(full_snapshot())
    assert set(data) == {
        "schema_version",
        "harness",
        "generation",
        "status",
        "status_at",
        "last_attempt_at",
        "last_success_at",
        "failure_reason",
        "drift_findings",
        "metrics",
    }
    assert data["schema_version"] == 1
    assert data["status_at"] == "2026-12-07T15:00:00.500000Z"
    first, second = data["metrics"]
    assert set(first) == {
        "account",
        "limit_group",
        "window",
        "window_kind",
        "window_duration_seconds",
        "resets_at",
        "remaining_percent",
        "availability",
        "precision",
        "completeness",
        "source",
        "blocking",
        "observed_at",
    }
    assert first["resets_at"] == "2026-12-07T18:00:00.000000Z"
    assert first["blocking"] == Blocking.UNKNOWN.value
    assert second["remaining_percent"] is None


def test_display_form_only_adds_freshness_and_is_rejected() -> None:
    """CA19 e CA4."""
    snapshot = full_snapshot()
    shown = to_display_dict(snapshot, DEFAULT_POLICIES, at(10))
    assert shown.pop("generated_at") == "2026-12-07T15:00:10.000000Z"
    assert [m.pop("freshness") for m in shown["metrics"]] == ["current", None]
    assert shown == to_dict(snapshot)
    with pytest.raises(SnapshotContractError):
        from_dict(to_display_dict(snapshot, DEFAULT_POLICIES, at(10)))


def mutate(path, value=None, *, delete=False, build=full_snapshot):
    data = copy.deepcopy(to_dict(build()))
    target = data
    for key in path[:-1]:
        target = target[key]
    if delete:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


@pytest.mark.parametrize(
    "data",
    [
        None,
        mutate(["schema_version"], 2),
        mutate(["schema_version"], True),
        mutate(["extra"], 1),
        mutate(["generation"], delete=True),
        mutate(["metrics", 0, "extra"], 1),
        mutate(["metrics", 0, "blocking"], delete=True),
        mutate(["metrics"], {}),
        mutate(["status_at"], "2026-12-07T15:00:00Z"),
        mutate(["status_at"], "2026-13-07T15:00:00.000000Z"),
        mutate(["metrics", 0, "remaining_percent"], 101),
        # CA27: cada caso viola só a regra testada
        mutate(["failure_reason"], "timeout"),
        mutate(["failure_reason"], None, build=broken_snapshot),
        mutate(["generation"], 0, build=disabled_snapshot),
        mutate(["status"], "absent"),
        mutate(["last_attempt_at"], None),
        mutate(["generation"], -1),
        mutate(["metrics", 1], to_dict(full_snapshot())["metrics"][0]),
        mutate(["metrics", 0, "source"], "agy_usage"),
        mutate(
            ["drift_findings"],
            [
                {
                    "path": [],
                    "category": "missing",
                    "expected": ["string"],
                    "found": None,
                    "count": 1,
                }
            ],
        ),
        mutate(["drift_findings", 0, "count"], 0, build=broken_snapshot),
        mutate(["drift_findings", 0, "path"], ["com espaço"], build=broken_snapshot),
    ],
)
def test_invalid_data(data) -> None:
    """CA20 e CA27."""
    with pytest.raises(SnapshotContractError):
        from_dict(data)


@pytest.mark.parametrize(
    "path",
    [
        ["schema_version"],
        ["harness"],
        ["generation"],
        ["status"],
        ["status_at"],
        ["metrics"],
        ["metrics", 0, "account"],
        ["metrics", 0, "window"],
        ["metrics", 0, "resets_at"],
        ["metrics", 0, "remaining_percent"],
        ["metrics", 0, "source"],
        ["drift_findings", 0, "path"],
        ["drift_findings", 0, "expected"],
        ["drift_findings", 0, "found"],
        # nomes de chave recebidos
        [SECRET],
        ["metrics", 0, SECRET],
        ["drift_findings", 0, SECRET],
    ],
)
def test_traceback_does_not_leak_secret(path) -> None:
    """CA20. O espaço invalida o segredo também nos campos de texto livre restrito."""
    value = f"{SECRET} " if path[-1] != SECRET else 1
    data = mutate(path, value, build=broken_snapshot)
    with pytest.raises(SnapshotContractError) as caught:
        from_dict(data)
    assert SECRET not in "".join(traceback.format_exception(caught.value))
