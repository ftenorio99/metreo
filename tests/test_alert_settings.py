"""Limiar do alerta de ritmo gravado (issue #17)."""

import json
import os

import pytest

from metreo.storage import alert_settings, files, records
from metreo.storage.snapshots import ReadError


@pytest.fixture(autouse=True)
def path(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    return tmp_path / "xdg" / "metreo" / "alerts" / "settings.json"


DAMAGED = [
    "{broken",
    json.dumps({"schema_version": 2, "entries": []}),
    *(
        json.dumps({"schema_version": 1, "entries": [entry]})
        for entry in (
            {"deficit_threshold": 1},
            {"deficit_threshold": 100.1},
            {"deficit_threshold": True},
            {"deficit_threshold": "10"},
            {"other": 10},
            10,
        )
    ),
]


def test_round_trip_private_and_off_by_default(path):
    """CA10 e CA13: ausente é desligado; arquivo `0600` em diretório `0700`."""
    assert alert_settings.load() is None
    assert not path.exists()
    previous = os.umask(0)
    try:
        alert_settings.save(1.1)
    finally:
        os.umask(previous)
    assert alert_settings.read() == (1.1, None)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    alert_settings.save(None)
    assert alert_settings.read() == (None, None)


@pytest.mark.parametrize("content", DAMAGED)
def test_damaged_file_is_preserved(path, content):
    """CA13."""
    files.ensure_private_dir(path.parent)
    path.write_text(content)
    assert alert_settings.read() == (None, ReadError.CORRUPT_STATE)
    for value in (10, None):
        with pytest.raises(records.CorruptState):
            alert_settings.save(value)
    assert path.read_text() == content


def test_failed_write_keeps_the_previous_value(path, monkeypatch):
    """CA13: gravação atômica."""
    alert_settings.save(10)

    def fail(*args, **kwargs):
        raise OSError("synthetic")

    monkeypatch.setattr(files.os, "replace", fail)
    with pytest.raises(records.StorageError):
        alert_settings.save(20)
    assert alert_settings.load() == 10


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1.5", 1.5),
        ("1.01", 1.01),
        ("100", 100.0),
        *((text, None) for text in ("", "1", "100.01", "0", "-5", "abc", "nan", "inf", "1,5")),
    ],
)
def test_parse_accepts_only_a_valid_threshold_with_a_decimal_point(text, value):
    """#69, CA6 e CA21: a regra comum à CLI e à TUI."""
    assert alert_settings.parse(text) == value
