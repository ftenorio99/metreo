"""Preferência das notificações gravada (issue #68)."""

import json
import os
from datetime import UTC, datetime

import pytest

from metreo.storage import files, notification_settings, records
from metreo.storage.notification_settings import Settings
from metreo.storage.snapshots import ReadError

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def path(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    return tmp_path / "xdg" / "metreo" / "alerts" / "notifications.json"


def test_private_atomic_write_under_its_own_lock(path, monkeypatch):
    """CA11: arquivo `0600`, diretório `0700`, trava própria e troca atômica."""
    previous = os.umask(0)
    try:
        notification_settings.save(False, lambda: NOW)
    finally:
        os.umask(previous)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert (path.parent / "notifications.lock").exists()
    assert not (path.parent / "settings.lock").exists()
    before = path.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("synthetic")

    with monkeypatch.context() as patch:
        patch.setattr(files.os, "replace", fail)
        with pytest.raises(records.StorageError):
            notification_settings.save(True, lambda: NOW)
    assert path.read_bytes() == before
    assert list(path.parent.glob(".metreo-*")) == []
    with files.locked(path.parent / "notifications.lock", 0):
        monkeypatch.setattr(records, "LOCK_SECONDS", 0)
        with pytest.raises(files.LockTimeout):
            notification_settings.save(True, lambda: NOW)


def test_since_is_set_only_when_turned_back_on(path):
    """CA8."""
    assert notification_settings.load() == Settings(True, None)
    assert notification_settings.save(True, lambda: NOW) == Settings(True, None)
    assert not path.exists()
    assert notification_settings.save(False, lambda: NOW) == Settings(False, None)
    assert notification_settings.save(True, lambda: NOW) == Settings(True, NOW)
    before = path.stat().st_mtime_ns, path.stat().st_ino
    assert notification_settings.save(True, lambda: NOW.replace(hour=15)) == Settings(True, NOW)
    assert (path.stat().st_mtime_ns, path.stat().st_ino) == before


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        json.dumps({"schema_version": 2, "entries": []}),
        *(
            json.dumps({"schema_version": 1, "entries": entries})
            for entries in (
                [10],
                [{"enabled": 1, "since": None}],
                [{"enabled": True, "since": "ontem"}],
                [{"enabled": True, "since": "2026-12-27T12:00:00"}],
                [{"enabled": True}],
                [{"enabled": True, "since": None}] * 2,
            )
        ),
    ],
)
def test_damaged_file_is_preserved(path, content):
    """CA10."""
    files.ensure_private_dir(path.parent)
    path.write_text(content)
    assert notification_settings.read() == (None, ReadError.CORRUPT_STATE)
    for enabled in (True, False):
        with pytest.raises(records.CorruptState):
            notification_settings.save(enabled, lambda: NOW)
    assert path.read_text() == content
