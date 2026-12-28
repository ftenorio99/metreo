"""Arquivo de cooldown (issue #70)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from metreo.storage import cooldown
from metreo.storage.records import CorruptState

T0 = datetime(2026, 12, 28, 12, tzinfo=UTC)
URLS = ("https://exemplo.invalid/a", "https://exemplo.invalid/b")


@pytest.mark.parametrize(
    ("elapsed", "active"),
    [(-1, False), (0, True), (299.999, True), (300, False)],
)
def test_active_window(tmp_path, elapsed, active):
    cooldown.start(tmp_path, URLS, T0)
    until = cooldown.active_until(tmp_path, URLS, T0 + timedelta(seconds=elapsed))
    assert until == (T0 + timedelta(seconds=300) if active else None)


def test_other_endpoint_and_absent_file(tmp_path):
    assert cooldown.active_until(tmp_path, URLS, T0) is None
    cooldown.start(tmp_path, URLS, T0)
    assert cooldown.active_until(tmp_path, URLS[:1], T0) is None


@pytest.mark.parametrize(
    "entries",
    [
        [{"endpoint": "a"}],
        [{"endpoint": "a", "started_at": 1}],
        [{"endpoint": "a", "started_at": "2026-12-28T12:00:00"}],
        [1],
        [{"endpoint": "a", "started_at": T0.isoformat()}] * 2,
    ],
)
def test_unexpected_fields_are_corrupt(tmp_path, entries):
    path = tmp_path / "cooldown.json"
    path.write_text(json.dumps({"schema_version": 1, "entries": entries}))
    with pytest.raises(CorruptState):
        cooldown.active_until(tmp_path, URLS, T0)


@pytest.mark.parametrize(("left", "seconds"), [(299.2, 300), (1.0, 1), (0.001, 1)])
def test_remaining_seconds_rounds_up(left, seconds):
    assert cooldown.remaining_seconds(T0 + timedelta(seconds=left), T0) == seconds
