"""Visão e serialização dos registros de alerta (issue #16)."""

from dataclasses import replace

import pytest
from factories import RESET, T0, identity

from metreo.core.alerts import (
    AccountRecord,
    AlertKind,
    EventRecord,
    IncidentRecord,
    PaceSetting,
    SeriesRecord,
    build_view,
    from_entry,
    to_entry,
)
from metreo.core.provider_health import Provider, ProviderIncident, Scope, Severity
from metreo.core.snapshot import Harness, WindowKind

DIGEST = "a" * 64
SERIES = SeriesRecord(
    harness=Harness.CLAUDE_CODE,
    account=None,
    limit_group=DIGEST,
    window="5h",
    window_kind=WindowKind.FIXED,
    resets_at=RESET,
    seen_at=T0,
    critical_active=True,
    pace_cycle=0,
)
ACCOUNT = AccountRecord(
    harness=Harness.CLAUDE_CODE, account=None, blocked=True, current=True, seen_at=T0
)
INCIDENT = IncidentRecord(
    provider=Provider.OPENAI,
    incident_id="abc",
    severity=Severity.MINOR,
    open=True,
    listed=True,
    current=True,
    seen_at=T0,
)
QUOTA_EVENT = EventRecord(
    id=DIGEST,
    kind=AlertKind.QUOTA_CRITICAL,
    at=T0,
    harness=Harness.CLAUDE_CODE,
    limit_group=DIGEST,
    window="5h",
)
BLOCKED_EVENT = EventRecord(id="b" * 64, kind=AlertKind.BLOCKED, at=T0, harness=Harness.CLAUDE_CODE)
INCIDENT_EVENT = EventRecord(
    id="c" * 64,
    kind=AlertKind.INCIDENT_OPENED,
    at=T0,
    provider=Provider.OPENAI,
    incident_id="abc",
    severity=Severity.MINOR,
)
EVERYTHING = (SERIES, ACCOUNT, INCIDENT, QUOTA_EVENT, BLOCKED_EVENT, INCIDENT_EVENT, PaceSetting())


def test_view_omits_disabled_harness_and_expired_cycles():
    active, _ = build_view(EVERYTHING, T0)
    assert {alert.kind for alert in active} == {
        AlertKind.QUOTA_CRITICAL,
        AlertKind.PACE_DEFICIT,
        AlertKind.BLOCKED,
        AlertKind.INCIDENT_OPENED,
    }
    active, _ = build_view(EVERYTHING, T0, disabled=frozenset({Harness.CLAUDE_CODE}))
    assert [alert.kind for alert in active] == [AlertKind.INCIDENT_OPENED]
    active, events = build_view(EVERYTHING, RESET)
    assert [alert.kind for alert in active] == [AlertKind.BLOCKED, AlertKind.INCIDENT_OPENED]
    assert len(events) == 3


def test_view_attaches_current_identities_and_incident():
    original = identity(account="pessoa@example.com")
    detail = ProviderIncident(
        id="abc",
        title="Falha",
        severity=Severity.MINOR,
        scope=Scope.PROVIDER,
        started_at=T0,
        updated_at=None,
        resolved_at=None,
        link="https://status.example/abc",
    )
    active, events = build_view(
        EVERYTHING,
        T0,
        series={SERIES.key: original},
        accounts={ACCOUNT.key: original},
        incidents={INCIDENT.key: detail},
    )
    for item in (*active, *events):
        if item.provider is None:
            assert item.identity == original
        else:
            assert item.incident == detail
    active, events = build_view(EVERYTHING, T0)
    assert {(item.identity, item.incident) for item in (*active, *events)} == {(None, None)}


def test_view_keeps_an_expired_series_whose_source_stopped_sending_the_reset():
    """Issue #17, CA24."""
    active, _ = build_view((replace(SERIES, reset_missing=True), PaceSetting()), RESET)
    assert [alert.kind for alert in active] == [AlertKind.QUOTA_CRITICAL, AlertKind.PACE_DEFICIT]


def test_records_round_trip():
    for record in (*EVERYTHING, replace(SERIES, reset_missing=True)):
        assert from_entry(to_entry(record)) == record


@pytest.mark.parametrize(
    "entry",
    [
        None,
        {"type": "other"},
        to_entry(SERIES) | {"extra": 1},
        to_entry(SERIES) | {"limit_group": "default"},
        to_entry(SERIES) | {"critical_fired": 1},
        to_entry(SERIES) | {"reset_missing": None},
        to_entry(SERIES) | {"seen_at": "2026-12-07T15:00:00"},
        to_entry(ACCOUNT) | {"account": "pessoa@example.com"},
        to_entry(INCIDENT_EVENT) | {"incident_id": None},
        to_entry(replace(QUOTA_EVENT, harness=None)),
    ],
)
def test_strict_reading_rejects_invalid_entries(entry):
    with pytest.raises((ValueError, TypeError)):
        from_entry(entry)
