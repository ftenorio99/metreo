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
from metreo.storage import dedup, history, history_key, records, secret_store
from metreo.storage.snapshots import (
    ReadError,
    SnapshotRead,
    load_snapshot,
    load_snapshot_strict,
    read_all,
)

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
    vault = tmp_path / "fake-vault"

    def lookup(attributes, *, environ):
        return vault.read_text() if vault.exists() else None

    def store(attributes, label, secret, *, environ):
        vault.write_text(secret)

    monkeypatch.setattr(secret_store, "lookup_strict", lookup)
    monkeypatch.setattr(secret_store, "store", store)
    return tmp_path / "metreo"


def pseudonym(metric_value):
    return replace(metric_value, identity=history.pseudonymize_identity(metric_value.identity))


def _claim_worker(queue):
    queue.put(dedup.claim("a" * 64, NOW))


def test_history_idempotence_conflict_and_retention(state):
    old = metric(NOW - timedelta(days=30, microseconds=1))
    boundary = metric(NOW - timedelta(days=30))
    new = metric()
    history.append_history(Harness.CODEX_CLI, (old, boundary, new), NOW)
    assert history.read_history(Harness.CODEX_CLI, NOW) == (pseudonym(boundary), pseudonym(new))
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
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    directory = state / "codex_cli"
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


def test_read_all_isolates_each_harness(tmp_path):
    corrupt = tmp_path / "codex_cli" / "snapshot.json"
    corrupt.parent.mkdir()
    corrupt.write_text("{broken")
    (tmp_path / "antigravity" / "snapshot.json").mkdir(parents=True)
    assert read_all(tmp_path) == {
        Harness.CLAUDE_CODE: SnapshotRead(),
        Harness.CODEX_CLI: SnapshotRead(error=ReadError.CORRUPT_STATE),
        Harness.ANTIGRAVITY: SnapshotRead(error=ReadError.UNREADABLE),
        Harness.OPENCODE_GO: SnapshotRead(),
    }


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
        pseudonym(metric(NOW - timedelta(seconds=1))),
        pseudonym(metric()),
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


def test_oversized_file_is_rejected_and_future_dedup_record_survives_clock_regression(
    state, monkeypatch
):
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
    assert dedup.claim("b" * 64, NOW) is True
    assert dedup.claim("a" * 64, NOW) is False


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
    assert set(history.read_history(Harness.CODEX_CLI, NOW)) == {pseudonym(one), pseudonym(other)}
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
        monkeypatch.setattr(records, "LOCK_SECONDS", 5)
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
        if path.name != "history.json":
            return original(path, data, **kwargs)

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
    assert history.read_history(Harness.CODEX_CLI, NOW) == (pseudonym(metric()),)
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


def test_pseudonymized_secret_fields_and_both_query_paths(state):
    original = metric()
    secret_account = "synthetic-secret-account"
    secret_group = "synthetic-secret-group"
    original = replace(
        original,
        identity=replace(original.identity, account=secret_account, limit_group=secret_group),
    )
    history.append_history(Harness.CODEX_CLI, (original,), NOW)
    pseudo = history.pseudonymize_identity(original.identity)
    assert pseudo.account != secret_account and pseudo.limit_group != secret_group
    assert len(pseudo.account) == len(pseudo.limit_group) == 64
    assert history.read_history(Harness.CODEX_CLI, NOW, original.identity) == (
        replace(original, identity=pseudo),
    )
    assert history.read_history_by_pseudonym(Harness.CODEX_CLI, pseudo, NOW) == (
        replace(original, identity=pseudo),
    )
    for path in state.rglob("*"):
        if path.is_file():
            assert secret_account.encode() not in path.read_bytes()
            assert secret_group.encode() not in path.read_bytes()
    assert pseudo == history.pseudonymize_identity(original.identity)
    assert history.pseudonymize_identity(metric().identity).account is None


def test_key_loss_or_divergence_preserves_existing_history(state, tmp_path):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    path = state / "codex_cli/history.json"
    original = path.read_bytes()
    vault = tmp_path / "fake-vault"
    key = vault.read_text()
    vault.unlink()
    with pytest.raises(history_key.HistoryKeyError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert not vault.exists()
    assert path.read_bytes() == original
    vault.write_text("a" * 64 if key != "a" * 64 else "b" * 64)
    with pytest.raises(history_key.HistoryKeyError):
        history.read_history(Harness.CODEX_CLI, NOW)
    assert path.read_bytes() == original


def test_empty_state_does_not_consult_vault_and_unavailability_preserves_data(state, monkeypatch):
    def unavailable(*args, **kwargs):
        raise secret_store.SecretStoreUnavailable("synthetic secret")

    monkeypatch.setattr(secret_store, "lookup_strict", unavailable)
    assert history.read_history(Harness.CODEX_CLI, NOW) == ()
    with pytest.raises(history_key.HistoryKeyError) as error:
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert "synthetic secret" not in str(error.value)
    assert not (state / "history-key.json").exists()
    assert not (state / "codex_cli/history.json").exists()


def test_missing_marker_with_history_does_not_create_key(state, tmp_path):
    directory = state / "codex_cli"
    directory.mkdir(parents=True)
    path = directory / "history.json"
    path.write_text("old contents")
    with pytest.raises(history_key.HistoryKeyError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert path.read_text() == "old contents"
    assert not (tmp_path / "fake-vault").exists()


def _first_write_worker(index):
    history.append_history(Harness.CODEX_CLI, (metric(NOW - timedelta(seconds=index)),), NOW)


def test_concurrent_first_writes_share_one_key(state, tmp_path):
    ctx = multiprocessing.get_context("fork")
    processes = [ctx.Process(target=_first_write_worker, args=(i,)) for i in range(6)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(10)
        assert process.exitcode == 0
    assert len((tmp_path / "fake-vault").read_text()) == 64
    assert len(history.read_history(Harness.CODEX_CLI, NOW)) == 6


def test_failed_marker_write_reuses_key_on_retry(state, tmp_path, monkeypatch):
    from metreo.storage import files

    original = files.write_atomic
    failed = [False]

    def fail_marker(path, data, **kwargs):
        if path.name == "history-key.json" and not failed[0]:
            failed[0] = True
            raise OSError("marker failure")
        return original(path, data, **kwargs)

    monkeypatch.setattr(files, "write_atomic", fail_marker)
    with pytest.raises(records.StorageError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    key = (tmp_path / "fake-vault").read_text()
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert (tmp_path / "fake-vault").read_text() == key
    assert len(history.read_history(Harness.CODEX_CLI, NOW)) == 1


def test_domains_separate_equal_values_and_filtered_query(state):
    import hmac

    original = metric()
    shared = "same-value"
    original = replace(
        original, identity=replace(original.identity, account=shared, limit_group=shared)
    )
    history.append_history(Harness.CODEX_CLI, (original,), NOW)
    pseudo = history.pseudonymize_identity(original.identity)
    key = bytes.fromhex((state.parent / "fake-vault").read_text())
    assert (
        pseudo.account
        == hmac.digest(key, b"metreo-history-v1\0account\0same-value", "sha256").hex()
    )
    assert (
        pseudo.limit_group
        == hmac.digest(key, b"metreo-history-v1\0limit_group\0same-value", "sha256").hex()
    )
    assert pseudo.account != pseudo.limit_group
    different = replace(original.identity, account="different")
    assert history.read_history(Harness.CODEX_CLI, NOW, different) == ()


def test_history_envelope_key_mismatch_is_preserved(state):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    path = state / "codex_cli/history.json"
    doc = json.loads(path.read_text())
    doc["key_check"] = "0" * 64
    path.write_text(json.dumps(doc))
    before = path.read_bytes()
    with pytest.raises(records.CorruptState):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert path.read_bytes() == before


def test_invalid_key_is_not_replaced(state, tmp_path):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    vault = tmp_path / "fake-vault"
    vault.write_text("invalid")
    path = state / "codex_cli/history.json"
    before = path.read_bytes()
    with pytest.raises(history_key.HistoryKeyError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert vault.read_text() == "invalid"
    assert path.read_bytes() == before


def test_store_failure_after_persisting_key_reuses_it(state, tmp_path, monkeypatch):
    original = secret_store.store
    first = [True]

    def write_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        if first[0]:
            first[0] = False
            raise secret_store.SecretStoreError("synthetic secret")

    monkeypatch.setattr(secret_store, "store", write_then_fail)
    with pytest.raises(history_key.HistoryKeyError) as error:
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert "synthetic secret" not in str(error.value)
    key = (tmp_path / "fake-vault").read_text()
    assert not (state / "history-key.json").exists()
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert (tmp_path / "fake-vault").read_text() == key
    assert len(history.read_history(Harness.CODEX_CLI, NOW)) == 1


def test_key_generated_through_fake_secret_tool_is_not_exposed(tmp_path, monkeypatch, capsys):
    import sys

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    directory = tmp_path / "bin"
    directory.mkdir()
    executable = directory / "secret-tool"
    vault = tmp_path / "fake-vault"
    calls = tmp_path / "calls.jsonl"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        f"vault = pathlib.Path({str(vault)!r})\n"
        f"calls = pathlib.Path({str(calls)!r})\n"
        "with calls.open('a') as out:\n"
        "    out.write(json.dumps({'args': sys.argv[1:], 'env': dict(os.environ)}) + '\\n')\n"
        "if sys.argv[1] == 'lookup':\n"
        "    if not vault.exists(): sys.exit(1)\n"
        "    sys.stdout.write(vault.read_text())\n"
        "elif sys.argv[1] == 'store':\n"
        "    vault.write_text(sys.stdin.read())\n"
    )
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(directory))
    monkeypatch.setenv("SYNTHETIC_ENV_SECRET", "private-environment-value")
    monkeypatch.setattr(secret_store, "_probe_absence", lambda *args: True)
    monkeypatch.setattr(history_key.secrets, "token_bytes", lambda size: b"\x9a" * size)
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    expected = "9a" * 32
    assert vault.read_text() == expected
    captured = capsys.readouterr()
    assert expected not in captured.out + captured.err
    assert expected not in calls.read_text()
    assert "private-environment-value" not in calls.read_text()
    for path in (tmp_path / "state/metreo").rglob("*"):
        if path.is_file():
            assert expected.encode() not in path.read_bytes()
    assert [json.loads(line)["args"][0] for line in calls.read_text().splitlines()] == [
        "lookup",
        "store",
        "lookup",
    ]


def test_history_tie_break_is_stable_for_series(state, monkeypatch):
    monkeypatch.setattr(records, "MAX_ENTRIES", 2)
    metrics = [
        replace(metric(), identity=replace(metric().identity, limit_group=f"group-{i}"))
        for i in range(3)
    ]
    history.append_history(Harness.CODEX_CLI, metrics, NOW)
    expected = sorted((pseudonym(m) for m in metrics), key=lambda m: m.identity.limit_group)[-2:]
    assert list(history.read_history(Harness.CODEX_CLI, NOW)) == expected


def test_unreadable_history_path_cannot_be_mistaken_for_absence(state, tmp_path, monkeypatch):
    from pathlib import Path

    original_stat = Path.stat

    def inaccessible(path, *args, **kwargs):
        if path.name == "history.json":
            raise PermissionError("synthetic-sensitive-path")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", inaccessible)
    with pytest.raises(records.StorageError) as error:
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert "synthetic-sensitive-path" not in str(error.value)
    assert not (tmp_path / "fake-vault").exists()
    assert not (state / "history-key.json").exists()


def test_locked_key_without_marker_never_creates_replacement(tmp_path, monkeypatch):
    import sys

    state_dir = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state_dir))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "secret-tool"
    calls = tmp_path / "calls"
    tool.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"open({str(calls)!r}, 'a').write(sys.argv[1] + '\\n')\n"
        "sys.exit(1)\n"
    )
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(secret_store, "_probe_absence", lambda *args: False)
    with pytest.raises(history_key.HistoryKeyError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert calls.read_text().splitlines() == ["lookup"]
    assert not (state_dir / "metreo/history-key.json").exists()
    assert not (state_dir / "metreo/codex_cli/history.json").exists()


def test_expired_strict_lock_never_attempts_flock(tmp_path, monkeypatch):
    from metreo.storage import files

    attempts = []
    monkeypatch.setattr(files.time, "monotonic", lambda: 5.0)
    monkeypatch.setattr(files.fcntl, "flock", lambda *args: attempts.append(args))
    with pytest.raises(files.LockTimeout):
        with files.locked(tmp_path / "lock", 5.0, strict_deadline=True):
            pytest.fail("trava concedida após o prazo")
    assert attempts == []


def test_clock_regression_keeps_history_readable_and_writable(state):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    earlier = NOW - timedelta(seconds=1)
    assert history.read_history(Harness.CODEX_CLI, earlier) == ()
    previous = metric(earlier - timedelta(seconds=1))
    history.append_history(Harness.CODEX_CLI, (previous,), earlier)
    assert history.read_history(Harness.CODEX_CLI, NOW) == (
        pseudonym(previous),
        pseudonym(metric()),
    )


def test_unavailable_vault_with_existing_history_preserves_data(state, monkeypatch):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    path = state / "codex_cli/history.json"
    marker = state / "history-key.json"
    before = (path.read_bytes(), marker.read_bytes())
    stores = []

    def unavailable(*args, **kwargs):
        raise secret_store.SecretStoreUnavailable("synthetic secret")

    monkeypatch.setattr(secret_store, "lookup_strict", unavailable)
    monkeypatch.setattr(secret_store, "store", lambda *args, **kwargs: stores.append(args))
    for call in (
        lambda: history.read_history(Harness.CODEX_CLI, NOW),
        lambda: history.append_history(Harness.CODEX_CLI, (metric(NOW),), NOW),
        lambda: history.pseudonymize_identity(metric().identity),
    ):
        with pytest.raises(history_key.HistoryKeyError) as error:
            call()
        assert "synthetic secret" not in str(error.value)
    assert (path.read_bytes(), marker.read_bytes()) == before
    assert stores == []


def test_marker_without_history_and_missing_key_never_creates_key(state, tmp_path):
    history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    (state / "codex_cli/history.json").unlink()
    marker = state / "history-key.json"
    before = marker.read_bytes()
    (tmp_path / "fake-vault").unlink()
    with pytest.raises(history_key.HistoryKeyError):
        history.read_history(Harness.CODEX_CLI, NOW)
    with pytest.raises(history_key.HistoryKeyError):
        history.append_history(Harness.CODEX_CLI, (metric(),), NOW)
    assert marker.read_bytes() == before
    assert not (tmp_path / "fake-vault").exists()
    assert not (state / "codex_cli/history.json").exists()
