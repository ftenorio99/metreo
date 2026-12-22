"""Modelo da saúde do provedor (issue #14)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from metreo.core.provider_health import (
    HARNESS_PROVIDER,
    HealthState,
    Provider,
    ProviderHealth,
    ProviderIncident,
    QueryResult,
    Scope,
    Severity,
    current_state,
    from_dict,
    select_incidents,
    to_dict,
    worst_state,
)
from metreo.core.snapshot import Harness

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
ORDER = ["operational", "maintenance", "degraded", "partial_outage", "major_outage"]


def incident(identifier="abc", *, started=timedelta(hours=1), resolved=None) -> ProviderIncident:
    return ProviderIncident(
        id=identifier,
        title=None,
        severity=Severity.MINOR,
        scope=Scope.PROVIDER,
        started_at=NOW - started,
        updated_at=None,
        resolved_at=None if resolved is None else NOW - resolved,
        link="https://status.opencode.ai",
    )


def health(**changes) -> ProviderHealth:
    values = {
        "provider": Provider.OPENCODE,
        "result": QueryResult.OK,
        "state": HealthState.DEGRADED,
        "incidents": (incident(),),
        "last_attempt_at": NOW,
        "last_success_at": NOW,
    }
    return ProviderHealth(**{**values, **changes})


def test_ca1_states_and_harness_map():
    assert [state.value for state in HealthState] == [*ORDER, "unknown"]
    assert set(HARNESS_PROVIDER) == set(Harness)


def test_ca1_worst_state_wins_in_order():
    states = [HealthState(name) for name in ORDER]
    for index, worst in enumerate(states):
        assert worst_state(states[: index + 1]) is worst
        assert worst_state(reversed(states[: index + 1])) is worst


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        ((), "unknown"),
        (("operational",), "unknown"),
        (("maintenance",), "maintenance"),
        (("major_outage", "operational"), "major_outage"),
    ],
)
def test_ca1_unknown_only_yields_to_worse_than_operational(others, expected):
    states = [HealthState.UNKNOWN, *map(HealthState, others)]
    assert worst_state(states) == expected


def test_ca4_incident_times_are_utc_and_round_trip():
    local = timezone(timedelta(hours=-3))
    moved = replace(incident(), started_at=NOW.astimezone(local), updated_at=NOW.astimezone(local))
    assert moved.started_at.utcoffset() == timedelta(0)
    assert moved.updated_at.utcoffset() == timedelta(0)
    stored = health(incidents=(moved,))
    assert from_dict(to_dict(stored)) == stored
    assert set(to_dict(stored)["incidents"][0]) == {
        "id",
        "title",
        "severity",
        "scope",
        "started_at",
        "updated_at",
        "resolved_at",
        "link",
    }


def test_ca7_keeps_open_and_recently_resolved():
    limit = incident("limite", resolved=timedelta(hours=24))
    old = incident("velho", resolved=timedelta(hours=24, seconds=1))
    opened = incident("aberto", started=timedelta(days=30))
    assert select_incidents([limit, old, opened], NOW) == (opened, limit)


def test_ca7_limit_puts_open_first_and_newest_first():
    opened = [incident(f"a{n}", started=timedelta(hours=n)) for n in range(30)]
    resolved = [
        incident(f"r{n}", started=timedelta(minutes=n), resolved=timedelta(0)) for n in range(30)
    ]
    selected = select_incidents([*reversed(resolved), *reversed(opened)], NOW)
    assert [item.id for item in selected] == [f"a{n}" for n in range(30)] + [
        f"r{n}" for n in range(20)
    ]


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(0), HealthState.DEGRADED),
        (timedelta(minutes=15), HealthState.DEGRADED),
        (timedelta(minutes=15, seconds=1), HealthState.UNKNOWN),
        (-timedelta(seconds=1), HealthState.UNKNOWN),
    ],
)
def test_ca12_current_state_expires(age, expected):
    assert current_state(health(), NOW + age) is expected


def test_ca12_without_a_valid_reading_is_unknown():
    assert current_state(None, NOW) is HealthState.UNKNOWN
    never = health(result=QueryResult.NO_SOURCE, last_success_at=None)
    assert current_state(never, NOW) is HealthState.UNKNOWN
