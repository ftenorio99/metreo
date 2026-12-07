"""Verificador de *schema drift* com formatos sintéticos."""

import math

import pytest
from factories import SECRET

from metreo.core.drift import (
    DriftCategory,
    DriftFinding,
    Field,
    ListOf,
    MapOf,
    Obj,
    Scalar,
    check_shape,
)
from metreo.core.snapshot import SnapshotContractError

MISSING = DriftCategory.MISSING
WRONG = DriftCategory.WRONG_TYPE
NULL = DriftCategory.NULL_NOT_ALLOWED
UNKNOWN = DriftCategory.UNKNOWN_FIELDS

SHAPE = Obj(
    {
        "limits": Field(
            MapOf(
                Obj(
                    {
                        "used": Field(Scalar("number")),
                        "count": Field(Scalar("integer"), required=False),
                        "note": Field(Scalar("string", nullable=True), required=False),
                    }
                )
            )
        ),
        "items": Field(ListOf(Scalar(("string", "boolean"))), required=False),
    }
)


def finding(path, category, expected=None, found=None, count=1):
    return DriftFinding(path=path, category=category, expected=expected, found=found, count=count)


@pytest.mark.parametrize(
    "payload",
    [
        {"limits": {}},
        {"limits": {"a": {"used": 1}}, "items": []},
        {"limits": {"a": {"used": 1.5, "count": 2, "note": None}}, "items": ["x", True]},
    ],
)
def test_conforming_payload(payload) -> None:
    """CA21."""
    assert check_shape(payload, SHAPE) == ()


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ([], finding((), WRONG, ("object",), "list")),
        (None, finding((), NULL, ("object",), "null")),
        ({}, finding(("limits",), MISSING, ("object",))),
        ({"limits": []}, finding(("limits",), WRONG, ("object",), "list")),
        ({"limits": {"a": {}}}, finding(("limits", "*", "used"), MISSING, ("number",))),
        (
            {"limits": {"a": {"used": True}}},
            finding(("limits", "*", "used"), WRONG, ("number",), "boolean"),
        ),
        (
            {"limits": {"a": {"used": math.nan}}},
            finding(("limits", "*", "used"), WRONG, ("number",), "non_finite"),
        ),
        (
            {"limits": {"a": {"used": 1, "count": 1.0}}},
            finding(("limits", "*", "count"), WRONG, ("integer",), "number"),
        ),
        (
            {"limits": {"a": {"used": None}}},
            finding(("limits", "*", "used"), NULL, ("number",), "null"),
        ),
        (
            {"limits": {}, "items": [1]},
            finding(("items", "[]"), WRONG, ("boolean", "string"), "integer"),
        ),
        ({"limits": {}, "items": {}}, finding(("items",), WRONG, ("list",), "object")),
        ({"limits": {}, "x": 1, "y": 2}, finding((), UNKNOWN, count=2)),
    ],
)
def test_classification(payload, expected) -> None:
    """CA21."""
    assert check_shape(payload, SHAPE) == (expected,)
    assert expected.category.is_breaking is (expected.category is not UNKNOWN)


def test_findings_are_aggregated_and_sorted() -> None:
    """CA21."""
    payload = {
        "limits": {"a": {"used": "1", "x": 1}, "b": {"used": "2", "y": 1}, "c": {"used": []}},
        "items": [1, 2, "ok"],
    }
    assert check_shape(payload, SHAPE) == (
        finding(("items", "[]"), WRONG, ("boolean", "string"), "integer", 2),
        finding(("limits", "*"), UNKNOWN, count=2),
        finding(("limits", "*", "used"), WRONG, ("number",), "list"),
        finding(("limits", "*", "used"), WRONG, ("number",), "string", 2),
    )


def test_findings_never_contain_payload_data() -> None:
    """CA22."""
    payload = {
        "limits": {SECRET: {"used": SECRET, SECRET: SECRET}},
        "items": SECRET,
        SECRET: SECRET,
    }
    findings = check_shape(payload, SHAPE)
    assert findings
    assert SECRET not in repr(findings)


@pytest.mark.parametrize(
    "build",
    [
        lambda: Scalar("float"),
        lambda: Scalar(()),
        lambda: Scalar(5),
        lambda: Scalar(None),
        lambda: Scalar((["string"],)),
        lambda: ListOf(5),
        lambda: MapOf(5),
        lambda: Field(5),
        lambda: check_shape(None, 5),
        lambda: Obj({"com espaço": Field(Scalar("string"))}),
        lambda: Obj({"*": Field(Scalar("string"))}),
    ],
)
def test_invalid_shape_declaration(build) -> None:
    with pytest.raises(SnapshotContractError):
        build()
