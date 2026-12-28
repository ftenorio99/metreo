"""Identidade da leitura gravada (issue #70)."""

import json

import pytest

from metreo.storage import source_identity

URL = "https://exemplo.invalid/uso"


def test_matches_only_the_recorded_endpoint_and_key(tmp_path):
    assert not source_identity.matches(tmp_path, URL, "chave")
    source_identity.record(tmp_path, URL, "chave")
    assert source_identity.matches(tmp_path, URL, "chave")
    assert not source_identity.matches(tmp_path, URL, "outra")
    assert not source_identity.matches(tmp_path, URL + "2", "chave")


def test_salt_changes_on_every_record(tmp_path):
    entries = []
    for _ in range(2):
        source_identity.record(tmp_path, URL, "chave")
        entries += json.loads((tmp_path / "source.json").read_text())["entries"]
    assert entries[0]["salt"] != entries[1]["salt"]
    assert entries[0]["fingerprint"] != entries[1]["fingerprint"]


@pytest.mark.parametrize(
    "entry",
    [1, {"salt": "zz", "fingerprint": "a"}, {"salt": "a" * 64}],
)
def test_unexpected_entry_is_another_identity(tmp_path, entry):
    path = tmp_path / "source.json"
    path.write_text(json.dumps({"schema_version": 1, "entries": [entry]}))
    assert not source_identity.matches(tmp_path, URL, "chave")


def test_system_error_is_raised(tmp_path):
    (tmp_path / "source.json").mkdir()
    with pytest.raises(OSError):
        source_identity.matches(tmp_path, URL, "chave")
