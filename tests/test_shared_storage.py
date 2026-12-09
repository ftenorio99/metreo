"""Persistência compartilhada e recuperação (SPEC-9)."""

import json
import multiprocessing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from metreo.core.snapshot import (
    Availability,
    Blocking,
    Completeness,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from metreo.storage import dedup, history, records
from metreo.storage.snapshots import load_snapshot, load_snapshot_strict

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def metric(at=NOW, value=50):
    return QuotaMetric(
        identity=QuotaIdentity(
            harness=Harness.CODEX_CLI,
            limit_group="default",
            window="5h",
            window_kind=WindowKind.FIXED,
            window_duration=18000,
        ),
        remaining_percent=value,
        availability=Availability.AVAILABLE,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CODEX_APP_SERVER,
        blocking=Blocking.UNKNOWN,
        observed_at=at,
    )


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path / "metreo"


def _claim_worker(queue):
    queue.put(dedup.claim("a" * 64, NOW))


def test_history_idempotence_conflict_and_retention(state):
    old = metric(NOW - timedelta(days=30, microseconds=1))
    boundary = metric(NOW - timedelta(days=30))
    new = metric()
    history.append_history(Harness.CODEX_CLI, (old, boundary, new), NOW)
    assert history.read_history(Harness.CODEX_CLI, NOW) == (boundary, new)
    path = state / "codex_cli/history.json"
    before = path.read_bytes()
    history.append_history(Harness.CODEX_CLI, (new,), NOW)
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        history.append_history(Harness.CODEX_CLI, (replace(new, remaining_percent=20),), NOW)
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        history.append_history(Harness.CODEX_CLI, (metric(NOW + timedelta(seconds=1)),), NOW)
    assert path.read_bytes() == before
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_dedup_concurrent_and_expiry(state):
    ctx = multiprocessing.get_context("fork")
    queue = ctx.Queue()
    children = [ctx.Process(target=_claim_worker, args=(queue,)) for _ in range(6)]
    for child in children:
        child.start()
    for child in children:
        child.join(10)
        assert child.exitcode == 0
    assert sum(queue.get(timeout=2) for _ in children) == 1
    assert dedup.claim("a" * 64, NOW + timedelta(days=30)) is False
    assert dedup.claim("a" * 64, NOW + timedelta(days=30, microseconds=1)) is True
    path = state / "alerts/dedup.json"
    assert path.stat().st_mode & 0o777 == 0o600


def test_corruption_is_sanitized_and_preserved(state):
    directory = state / "alerts"
    directory.mkdir(parents=True)
    path = directory / "dedup.json"
    path.write_text('{"secret-token":')
    before = path.read_bytes()
    with pytest.raises(records.CorruptState) as error:
        dedup.claim("a" * 64, NOW)
    assert "secret-token" not in str(error.value)
    assert path.read_bytes() == before
    assert history.read_history(Harness.CODEX_CLI, NOW) == ()


def test_history_rejects_unknown_and_conflicting_schema(state):
    directory = state / "codex_cli"
    directory.mkdir(parents=True)
    path = directory / "history.json"
    path.write_text(json.dumps({"schema_version": 2, "entries": []}))
    before = path.read_bytes()
    with pytest.raises(records.CorruptState):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert path.read_bytes() == before


def test_strict_snapshot_distinguishes_missing_and_corrupt(tmp_path):
    path = tmp_path / "snapshot.json"
    assert load_snapshot_strict(path, Harness.CODEX_CLI) is None
    path.write_text("{broken")
    assert load_snapshot(path, Harness.CODEX_CLI) is None
    with pytest.raises(records.CorruptState):
        load_snapshot_strict(path, Harness.CODEX_CLI)
    assert path.read_text() == "{broken"


def test_limits_apply_without_losing_active_identifiers(state, monkeypatch):
    monkeypatch.setattr(records, "MAX_ENTRIES", 2)
    assert dedup.claim("a" * 64, NOW)
    assert dedup.claim("b" * 64, NOW)
    path = state / "alerts/dedup.json"
    before = path.read_bytes()
    with pytest.raises(records.StorageLimit):
        dedup.claim("c" * 64, NOW)
    assert path.read_bytes() == before
    assert dedup.claim("a" * 64, NOW) is False
    history.append_history(
        Harness.CODEX_CLI,
        (metric(NOW - timedelta(seconds=2)), metric(NOW - timedelta(seconds=1)), metric()),
        NOW,
    )
    assert history.read_history(Harness.CODEX_CLI, NOW) == (
        metric(NOW - timedelta(seconds=1)),
        metric(),
    )


def test_atomic_failure_preserves_previous_file(state, monkeypatch):
    from metreo.storage import files

    assert dedup.claim("a" * 64, NOW)
    path = state / "alerts/dedup.json"
    before = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("synthetic secret")

    monkeypatch.setattr(files.os, "replace", fail_replace)
    with pytest.raises(records.StorageError) as error:
        dedup.claim("b" * 64, NOW)
    assert "synthetic secret" not in str(error.value)
    assert path.read_bytes() == before
    assert not list(path.parent.glob(f"{files.TEMP_PREFIX}*"))


def test_oversized_file_and_future_dedup_record_are_rejected(state, monkeypatch):
    directory = state / "alerts"
    directory.mkdir(parents=True)
    path = directory / "dedup.json"
    monkeypatch.setattr(records, "MAX_BYTES", 100)
    path.write_bytes(b"x" * 101)
    with pytest.raises(records.CorruptState):
        dedup.claim("a" * 64, NOW)
    assert path.read_bytes() == b"x" * 101
    monkeypatch.setattr(records, "MAX_BYTES", 1024)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "entries": [{"id": "a" * 64, "at": (NOW + timedelta(seconds=1)).isoformat()}],
            }
        )
    )
    with pytest.raises(records.CorruptState):
        dedup.claim("b" * 64, NOW)


@pytest.mark.parametrize("command", ["codex", "antigravity", "opencode-go"])
def test_corrupt_snapshot_never_starts_collector_or_overwrites(state, monkeypatch, command):
    from metreo.interfaces.cli.main import main

    harness = {
        "codex": "codex_cli",
        "antigravity": "antigravity",
        "opencode-go": "opencode_go",
    }[command]
    directory = state / harness
    directory.mkdir(parents=True)
    path = directory / "snapshot.json"
    path.write_text("{damaged")
    monkeypatch.setenv("PATH", "/nonexistent")
    assert main([command, "collect", "--force"]) == 1
    assert path.read_text() == "{damaged"


def test_history_identity_separates_accounts_and_rejects_wrong_harness(state):
    one = metric()
    other = replace(one, identity=replace(one.identity, account="account-2"))
    history.append_history(Harness.CODEX_CLI, (one, other), NOW)
    assert set(history.read_history(Harness.CODEX_CLI, NOW)) == {one, other}
    with pytest.raises(ValueError):
        history.append_history(Harness.ANTIGRAVITY, (one,), NOW)


def _history_worker(index):
    history.append_history(Harness.CODEX_CLI, (metric(NOW - timedelta(seconds=index)),), NOW)


def test_concurrent_history_writes_do_not_lose_observations(state):
    ctx = multiprocessing.get_context("fork")
    processes = [ctx.Process(target=_history_worker, args=(i,)) for i in range(8)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(10)
        assert process.exitcode == 0
    assert len(history.read_history(Harness.CODEX_CLI, NOW)) == 8


def test_lock_timeout_preserves_state_and_other_domain(state, monkeypatch):
    import time

    from metreo.storage import files

    assert dedup.claim("a" * 64, NOW)
    lock = state / "alerts/dedup.lock"
    before = (state / "alerts/dedup.json").read_bytes()
    monkeypatch.setattr(records, "LOCK_SECONDS", 0)
    with files.locked(lock, time.monotonic() + 1):
        with pytest.raises(files.LockTimeout):
            dedup.claim("b" * 64, NOW)
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert (state / "alerts/dedup.json").read_bytes() == before


def test_real_entry_limits_and_deterministic_order(state):
    entries = tuple(metric(NOW - timedelta(microseconds=i)) for i in range(10001))
    history.append_history(Harness.CODEX_CLI, entries, NOW)
    saved = history.read_history(Harness.CODEX_CLI, NOW)
    assert len(saved) == 10000
    assert saved[0].observed_at == NOW - timedelta(microseconds=9999)
    assert saved[-1].observed_at == NOW
    directory = state / "alerts"
    directory.mkdir(parents=True)
    path = directory / "dedup.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "entries": [{"id": f"{i:064x}", "at": NOW.isoformat()} for i in range(10000)],
            }
        )
    )
    before = path.read_bytes()
    with pytest.raises(records.StorageLimit):
        dedup.claim(f"{10000:064x}", NOW)
    assert path.read_bytes() == before


def test_history_and_snapshot_temporary_files_are_isolated(state):
    from metreo.storage import files

    directory = state / "codex_cli"
    files.ensure_private_dir(directory)
    snapshot_leftover = directory / f"{files.TEMP_PREFIX}snapshot"
    history_leftover = directory / ".metreo-history-tmp-orphan"
    snapshot_leftover.write_text("snapshot")
    history_leftover.write_text("history")
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert snapshot_leftover.read_text() == "snapshot"
    assert not history_leftover.exists()
    active_history = directory / ".metreo-history-tmp-active"
    active_history.write_text("history")
    files.remove_leftovers(directory)
    assert active_history.read_text() == "history"
    assert not snapshot_leftover.exists()


def test_snapshot_cleanup_during_history_write_preserves_both(state, monkeypatch):
    import threading

    from metreo.storage import files

    directory = state / "codex_cli"
    files.ensure_private_dir(directory)
    ready = threading.Event()
    release = threading.Event()
    errors = []
    original = files.write_atomic

    def delayed_write(path, data, **kwargs):
        def pause():
            ready.set()
            assert release.wait(5)

        return original(path, data, before_replace=pause, **kwargs)

    monkeypatch.setattr(files, "write_atomic", delayed_write)

    def append():
        try:
            history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=append)
    thread.start()
    try:
        assert ready.wait(5)
        files.remove_leftovers(directory)
        original(directory / "snapshot.json", b"snapshot")
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert not errors
    assert history.read_history(Harness.CODEX_CLI, NOW) == (metric(),)
    assert (directory / "snapshot.json").read_bytes() == b"snapshot"


def test_lock_does_not_retry_at_deadline(tmp_path, monkeypatch):
    from metreo.storage import files

    clock = iter((0.0, 5.0))
    attempts = []

    def busy_then_free(fd, operation):
        attempts.append(operation)
        if len(attempts) == 1:
            raise BlockingIOError

    monkeypatch.setattr(files.fcntl, "flock", busy_then_free)
    monkeypatch.setattr(files.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(files.time, "sleep", lambda delay: None)
    with pytest.raises(files.LockTimeout):
        with files.locked(tmp_path / "lock", 5.0):
            pytest.fail("a trava foi concedida no prazo esgotado")
    assert len(attempts) == 1
