"""Integração isolada da CLI Antigravity (SPEC-7)."""

import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from metreo.core.snapshot import CollectorStatus, FailureReason, Harness
from metreo.interfaces.cli.main import main
from metreo.storage.snapshots import load_snapshot


def fake_agy(path: Path, payload: str, extra: str = "") -> None:
    script = (
        f"""#!{sys.executable}\nimport os, sys, time\n{extra}\nsys.stdout.write({payload!r})\n"""
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(0o700)


def test_parser_validates_explicit_path_before_state(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    assert main(["antigravity", "collect", "--agy", str(tmp_path / "missing")]) == 2
    assert not state.exists()
    assert "não é um executável" in capsys.readouterr().err


def test_success_executes_fake_and_writes_private_snapshot(tmp_path, monkeypatch):
    state, home = tmp_path / "state", tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    executable = tmp_path / "agy"
    payload = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini",
                            "buckets": [
                                {"id": "gemini-x", "window": "5h", "remaining_fraction": 0.5}
                            ],
                        }
                    ]
                }
            },
        }
    )
    fake_agy(executable, payload)
    assert main(["antigravity", "collect", "--agy", str(executable)]) == 0
    directory = state / "metreo" / "antigravity"
    snapshot = load_snapshot(directory / "snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.status is CollectorStatus.OK
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / "snapshot.json").stat().st_mode) == 0o600


def test_nonzero_failure_is_sanitized_and_keeps_snapshot(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    executable = tmp_path / "agy"
    fake_agy(executable, "synthetic-secret", "sys.stderr.write('stderr-secret')\nsys.exit(7)")
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 1
    captured = capsys.readouterr()
    assert "synthetic-secret" not in captured.out + captured.err
    assert "stderr-secret" not in captured.out + captured.err
    snapshot = load_snapshot(
        state / "metreo" / "antigravity" / "snapshot.json", Harness.ANTIGRAVITY
    )
    assert snapshot is not None
    assert snapshot.status is CollectorStatus.FAILED
    assert snapshot.failure_reason is FailureReason.PROCESS_ERROR


def test_child_environment_is_allowlisted(monkeypatch):
    from metreo.interfaces.cli.antigravity import child_env

    result = child_env({"PATH": "/bin", "HOME": "/tmp", "SECRET": "value", "https_proxy": "proxy"})
    assert result == {"PATH": "/bin", "HOME": "/tmp", "https_proxy": "proxy"}


def test_missing_executable_records_absent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert main(["antigravity", "collect", "--force"]) == 1
    expected = "antigravity: agy não encontrado no PATH; indique-o com --agy\n"
    assert capsys.readouterr() == ("", expected)
    snapshot = load_snapshot(
        tmp_path / "state/metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY
    )
    assert snapshot is not None and snapshot.status is CollectorStatus.ABSENT


def test_missing_path_does_not_use_system_default(tmp_path, monkeypatch):
    state = tmp_path / "state"
    bindir = tmp_path / "system-bin"
    bindir.mkdir()
    fake_agy(bindir / "agy", _body())
    monkeypatch.setattr(os, "confstr", lambda name: str(bindir))
    monkeypatch.delenv("PATH", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))

    assert main(["antigravity", "collect", "--force"]) == 1
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.status is CollectorStatus.ABSENT


def test_path_lookup_resolves_relative_path_before_changing_cwd(tmp_path, monkeypatch):
    state = tmp_path / "state"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    executable = bindir / "agy"
    fake_agy(executable, _body())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("PATH", "bin")
    assert main(["antigravity", "collect", "--force"]) == 0
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.status is CollectorStatus.OK


def test_exec_contract_and_exact_output_limit(tmp_path, monkeypatch):
    state, home = tmp_path / "state", tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("SYNTHETIC_SECRET", "do-not-inherit")
    capture = tmp_path / "capture.json"
    executable = tmp_path / "agy"
    payload = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": []}}})
    fake_agy(
        executable,
        payload,
        "import json\n"
        f"open({str(capture)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], "
        f"'cwd': os.getcwd(), 'env': dict(os.environ), 'stdin': sys.stdin.read(), "
        f"'pid': os.getpid(), 'pgrp': os.getpgrp()}}))\n",
    )
    from metreo.collectors import antigravity as collector

    real_popen = collector.subprocess.Popen
    popen_options = {}

    def recording_popen(*args, **kwargs):
        popen_options.update(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(collector.subprocess, "Popen", recording_popen)
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 0
    recorded = json.loads(capture.read_text())
    assert recorded["argv"] == ["usage", "--json"]
    assert recorded["cwd"].endswith("metreo/antigravity")
    assert "SYNTHETIC_SECRET" not in recorded["env"]
    assert recorded["stdin"] == ""
    assert recorded["pid"] == recorded["pgrp"]
    assert popen_options["shell"] is False
    assert popen_options["stdin"] == subprocess.DEVNULL
    assert popen_options["stdout"] == subprocess.PIPE
    assert popen_options["stderr"] == subprocess.DEVNULL
    assert popen_options["close_fds"] is True
    assert popen_options["start_new_session"] is True

    from metreo.collectors.antigravity import MAX_OUTPUT_BYTES

    exact = tmp_path / "exact"
    # A syntactically valid JSON document padded to the inclusive byte limit.
    padded = payload + " " * (MAX_OUTPUT_BYTES - len(payload.encode()))
    fake_agy(exact, padded)
    assert main(["antigravity", "collect", "--agy", str(exact), "--force"]) == 0
    over = tmp_path / "over"
    fake_agy(over, padded + " ")
    assert main(["antigravity", "collect", "--agy", str(over), "--force"]) == 1
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.failure_reason is FailureReason.INVALID_RESPONSE


@pytest.mark.parametrize(
    "signum, expected", [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)]
)
def test_signal_interrupts_without_writing_snapshot(tmp_path, signum, expected):
    state, ready, child_ready, terminated = (
        tmp_path / "state",
        tmp_path / "ready",
        tmp_path / "child.ready",
        tmp_path / "child.terminated",
    )
    executable = tmp_path / "agy"
    child_code = (
        "import os,signal,time\n"
        f"def done(*_):\n    open({str(terminated)!r}, 'w').write('done')\n    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, done)\n"
        f"open({str(child_ready)!r}, 'w').write('ready')\n"
        "time.sleep(60)"
    )
    fake_agy(
        executable,
        _body(),
        "import subprocess\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"while not os.path.exists({str(child_ready)!r}): time.sleep(0.01)\n"
        f"open({str(ready)!r}, 'w').write('ready')\n"
        "time.sleep(60)",
    )
    env = dict(os.environ, XDG_STATE_HOME=str(state))
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "metreo",
            "antigravity",
            "collect",
            "--agy",
            str(executable),
            "--force",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    deadline = time.monotonic() + 8
    while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists()
    process.send_signal(signum)
    stdout, stderr = process.communicate(timeout=10)
    assert process.returncode == expected
    assert stdout == b""
    assert stderr.decode().strip() == "antigravity: coleta interrompida"
    assert not (state / "metreo/antigravity/snapshot.json").exists()
    assert terminated.exists()


def test_timeout_kills_process_group_and_records_timeout(tmp_path, monkeypatch):
    from metreo.collectors import antigravity as collector

    state, child_pid, terminated = (
        tmp_path / "state",
        tmp_path / "child.pid",
        tmp_path / "terminated",
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setattr(collector, "TIMEOUT", 0.1)
    child_code = (
        "import os,signal,time\n"
        f"def done(*_):\n    open({str(terminated)!r}, 'w').write('done')\n    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, done)\n"
        "time.sleep(60)"
    )
    executable = tmp_path / "agy"
    fake_agy(
        executable,
        _body(),
        "import subprocess\n"
        f"child=subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        f"open({str(child_pid)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)",
    )
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 1
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.failure_reason is FailureReason.TIMEOUT
    assert terminated.exists()
    from metreo.storage import files

    with files.locked(state / "metreo/antigravity/collect.lock", time.monotonic() + 0.1):
        pass
    pid = int(child_pid.read_text())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        state_line = Path(f"/proc/{pid}/stat").read_text().split()[2]
        assert state_line == "Z"


def test_snapshot_lock_is_free_while_agy_runs(tmp_path):
    from metreo.storage import files

    state, ready, executable = tmp_path / "state", tmp_path / "ready", tmp_path / "agy"
    fake_agy(executable, _body(), f"open({str(ready)!r}, 'w').write('ready')\ntime.sleep(0.5)")
    env = dict(os.environ, XDG_STATE_HOME=str(state))
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "metreo",
            "antigravity",
            "collect",
            "--agy",
            str(executable),
            "--force",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    deadline = time.monotonic() + 8
    while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists()
    directory = state / "metreo/antigravity"
    with files.locked(directory / "snapshot.lock", time.monotonic() + 0.1):
        pass
    assert process.wait(timeout=8) == 0


def test_concurrent_collection_lock_starts_only_one_agy(tmp_path):
    state, ready, count, executable = (
        tmp_path / "state",
        tmp_path / "ready",
        tmp_path / "count",
        tmp_path / "agy",
    )
    fake_agy(
        executable,
        _body(),
        f"open({str(count)!r}, 'a').write('x')\n"
        f"open({str(ready)!r}, 'w').write('ready')\n"
        "time.sleep(0.5)",
    )
    env = dict(os.environ, XDG_STATE_HOME=str(state))
    argv = [
        sys.executable,
        "-m",
        "metreo",
        "antigravity",
        "collect",
        "--agy",
        str(executable),
        "--force",
    ]
    first = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    deadline = time.monotonic() + 8
    while not ready.exists() and first.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists()
    second = subprocess.run(argv, capture_output=True, env=env, timeout=8)
    assert second.returncode == 0
    assert first.wait(timeout=8) == 0
    assert count.read_text() == "x"


def test_successful_response_terminates_descendant_process(tmp_path, monkeypatch):
    state, child_pid, terminated = (
        tmp_path / "state",
        tmp_path / "child.pid",
        tmp_path / "terminated",
    )
    child_ready = tmp_path / "child.ready"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    child_code = (
        "import os,signal,time\n"
        f"def done(*_):\n    open({str(terminated)!r}, 'w').write('done')\n    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, done)\n"
        f"open({str(child_ready)!r}, 'w').write('ready')\n"
        "time.sleep(60)"
    )
    executable = tmp_path / "agy"
    fake_agy(
        executable,
        _body(),
        "import subprocess\n"
        f"child=subprocess.Popen([sys.executable, '-c', {child_code!r}], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"open({str(child_pid)!r}, 'w').write(str(child.pid))\n"
        f"while not os.path.exists({str(child_ready)!r}): time.sleep(0.01)\n",
    )
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 0
    assert terminated.exists()
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.status is CollectorStatus.OK


def _body(fraction=0.5, window="5h"):
    return json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini",
                            "buckets": [
                                {"id": "gemini-x", "window": window, "remaining_fraction": fraction}
                            ],
                        }
                    ]
                }
            },
        }
    )


CORRUPT = (
    "antigravity: antigravity/snapshot.json está corrompido ou é de outra versão e foi "
    'preservado; veja "Recuperação de estado local" no README\n'
)


@pytest.mark.parametrize(
    "content",
    [b"{quebrado", b'{"schema_version": 999}', "outro-harness"],
    ids=["corrompido", "versao", "outro-harness"],
)
def test_corrupted_snapshot_is_reported_and_preserved(tmp_path, monkeypatch, capsys, content):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    path = tmp_path / "state/metreo/antigravity/snapshot.json"
    marker = tmp_path / "queried"
    executable = tmp_path / "agy"
    fake_agy(executable, _body(), f"open({str(marker)!r}, 'w').close()")
    command = ["antigravity", "collect", "--agy", str(executable), "--force"]
    assert main(command) == 0
    if content == "outro-harness":
        content = json.dumps(json.loads(path.read_bytes()) | {"harness": "codex_cli"}).encode()
    path.write_bytes(content)
    marker.unlink()
    capsys.readouterr()

    assert main(command) == 1
    assert capsys.readouterr() == ("", CORRUPT)
    assert not marker.exists()
    assert path.read_bytes() == content


def test_snapshot_corrupted_during_the_query_is_preserved(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    executable = tmp_path / "agy"
    fake_agy(executable, _body(), "open('snapshot.json', 'w').write('{quebrado')")

    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 1
    assert capsys.readouterr() == ("", CORRUPT)
    path = tmp_path / "state/metreo/antigravity/snapshot.json"
    assert path.read_bytes() == b"{quebrado"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora a permissão de leitura")
def test_snapshot_without_read_permission_is_a_state_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    executable = tmp_path / "agy"
    fake_agy(executable, _body())
    command = ["antigravity", "collect", "--agy", str(executable), "--force"]
    assert main(command) == 0
    path = tmp_path / "state/metreo/antigravity/snapshot.json"
    capsys.readouterr()
    path.chmod(0o000)
    try:
        assert main(command) == 1
    finally:
        path.chmod(0o600)
    expected = "antigravity: não foi possível acessar o estado do METREO\n"
    assert capsys.readouterr() == ("", expected)


def test_parser_errors_are_sanitized(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    cases = [
        ("{malformed", FailureReason.INVALID_RESPONSE),
        ('{"status":"SUCCESS","status":"ERROR"}', FailureReason.INVALID_RESPONSE),
        (
            json.dumps({"status": "ERROR", "command": {"data": {"groups": []}}}),
            FailureReason.PROCESS_ERROR,
        ),
    ]
    for index, (payload, reason) in enumerate(cases):
        executable = tmp_path / f"agy-{index}"
        fake_agy(executable, payload, "sys.stderr.write('stderr-private-value')")
        assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 1
        output = capsys.readouterr()
        assert "stderr-private-value" not in output.out + output.err
        snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
        assert snapshot is not None and snapshot.failure_reason is reason


def test_invalid_utf8_and_nested_invalid_response_are_rejected(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    executable = tmp_path / "agy-bytes"
    script = f"#!{sys.executable}\nimport sys\nsys.stdout.buffer.write(b'\\xff')\n"
    executable.write_text(script)
    executable.chmod(0o700)
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 1
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot is not None and snapshot.failure_reason is FailureReason.INVALID_RESPONSE


def test_success_then_failure_preserves_metrics_then_success_refreshes(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from metreo.interfaces.cli import antigravity as command

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    time = [datetime(2026, 1, 1, tzinfo=UTC)]

    def clock():
        return time[0]

    ok, failed = tmp_path / "ok", tmp_path / "failed"
    fake_agy(ok, _body(0.5))
    fake_agy(failed, _body(0.1), "sys.exit(9)")
    assert command.collect(str(ok), True, now=clock) == 0
    first = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    original = first.metrics[0]
    time[0] += timedelta(seconds=1)
    assert command.collect(str(failed), True, now=clock) == 1
    after_failure = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert after_failure.status is CollectorStatus.FAILED
    assert after_failure.failure_reason is FailureReason.PROCESS_ERROR
    assert after_failure.last_success_at == first.last_success_at
    assert after_failure.metrics[0].remaining_percent == original.remaining_percent
    assert after_failure.metrics[0].observed_at == original.observed_at
    assert after_failure.metrics[0].availability.value == "unavailable"
    time[0] += timedelta(seconds=1)
    assert command.collect(str(ok), True, now=clock) == 0
    restored = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert restored.status is CollectorStatus.OK and restored.failure_reason is None
    assert restored.metrics[0].remaining_percent == 50


@pytest.mark.parametrize(
    "mode, reason",
    [
        ("timeout", FailureReason.TIMEOUT),
        ("invalid", FailureReason.INVALID_RESPONSE),
        ("drift", FailureReason.SCHEMA_DRIFT),
    ],
)
def test_timeout_invalid_and_drift_preserve_last_success(tmp_path, monkeypatch, mode, reason):
    from datetime import UTC, datetime, timedelta

    from metreo.collectors import antigravity as collector
    from metreo.interfaces.cli import antigravity as command

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    time_now = [datetime(2026, 1, 1, tzinfo=UTC)]

    def clock():
        return time_now[0]

    valid = tmp_path / "valid"
    fake_agy(valid, _body(0.5))
    assert command.collect(str(valid), True, now=clock) == 0
    previous = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    failed = tmp_path / "failed"
    if mode == "timeout":
        monkeypatch.setattr(collector, "TIMEOUT", 0.1)
        fake_agy(failed, _body(), "time.sleep(60)")
    elif mode == "invalid":
        fake_agy(failed, "{invalid")
    else:
        fake_agy(failed, json.dumps({"status": "SUCCESS"}))
    time_now[0] += timedelta(seconds=1)
    assert command.collect(str(failed), True, now=clock) == 1
    current = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert current.failure_reason is reason
    assert current.last_success_at == previous.last_success_at
    assert current.metrics[0].remaining_percent == previous.metrics[0].remaining_percent
    assert current.metrics[0].observed_at == previous.metrics[0].observed_at
    assert current.metrics[0].availability.value == "unavailable"


def test_success_interval_boundaries_and_force(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from metreo.interfaces.cli import antigravity as command

    state, executable, count = tmp_path / "state", tmp_path / "agy", tmp_path / "count"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("PATH", "/usr/bin")
    payload = _body()
    fake_agy(
        executable,
        payload,
        f"open({str(count)!r}, 'a').write('x')",
    )
    time = [datetime(2026, 1, 1, tzinfo=UTC)]

    def clock():
        return time[0]

    assert command.collect(str(executable), False, now=clock) == 0
    original = (state / "metreo/antigravity/snapshot.json").read_bytes()
    for seconds, calls in ((0, 1), (29, 1), (30, 2)):
        time[0] = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
        assert command.collect(str(executable), False, now=clock) == 0
        assert len(count.read_text()) == calls
        if seconds < 30:
            assert (state / "metreo/antigravity/snapshot.json").read_bytes() == original
    time[0] += timedelta(seconds=1)
    assert command.collect(str(executable), True, now=clock) == 0
    assert len(count.read_text()) == 3
    assert original != (state / "metreo/antigravity/snapshot.json").read_bytes()


def test_failed_interval_boundaries_and_future_attempt_collects(tmp_path, monkeypatch, capsys):
    from datetime import UTC, datetime, timedelta

    from metreo.interfaces.cli import antigravity as command

    state, executable, count = tmp_path / "state", tmp_path / "agy", tmp_path / "count"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    fake_agy(
        executable,
        json.dumps({"status": "ERROR", "command": {"data": {"groups": []}}}),
        f"open({str(count)!r}, 'a').write('x')",
    )
    base = datetime(2026, 1, 1, tzinfo=UTC)
    time = [base]

    def clock():
        return time[0]

    assert command.collect(str(executable), False, now=clock) == 1
    stored = (state / "metreo/antigravity/snapshot.json").read_bytes()
    reason = json.loads(stored)["failure_reason"]
    skipped = (
        f"antigravity: coleta pulada: a última tentativa falhou ({reason}); "
        "use --force para tentar de novo\n"
    )
    capsys.readouterr()
    for seconds in (0, 119):
        time[0] = base + timedelta(seconds=seconds)
        # O caminho de `--agy` válido não fura o intervalo.
        assert command.collect(str(executable), False, now=clock) == 1
        assert capsys.readouterr() == ("", skipped)
        assert len(count.read_text()) == 1
        assert (state / "metreo/antigravity/snapshot.json").read_bytes() == stored
    time[0] = base + timedelta(seconds=120)
    assert command.collect(str(executable), False, now=clock) == 1
    assert len(count.read_text()) == 2
    # A recorded attempt in the future never activates the cooldown.
    snapshot_path = state / "metreo/antigravity/snapshot.json"
    snapshot = load_snapshot(snapshot_path, Harness.ANTIGRAVITY)
    time[0] = base + timedelta(seconds=119)
    from dataclasses import replace

    from metreo.storage.snapshots import save_snapshot

    save_snapshot(snapshot_path, replace(snapshot, last_attempt_at=base + timedelta(seconds=500)))
    assert command.collect(str(executable), False, now=clock) == 1
    assert len(count.read_text()) == 3


def test_absent_interval_boundaries_and_force(tmp_path, monkeypatch, capsys):
    from datetime import UTC, datetime, timedelta

    from metreo.interfaces.cli import antigravity as command

    state, executable, count = tmp_path / "state", tmp_path / "agy", tmp_path / "count"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    fake_agy(executable, _body(), f"open({str(count)!r}, 'a').write('x')")
    base = datetime(2026, 1, 1, tzinfo=UTC)
    assert command.collect(None, False, now=lambda: base) == 1
    stored = (state / "metreo/antigravity/snapshot.json").read_bytes()
    skipped = (
        "antigravity: coleta pulada: o harness não foi encontrado na última tentativa; "
        "use --force para tentar de novo\n"
    )
    capsys.readouterr()
    for seconds in (0, 29):
        moment = base + timedelta(seconds=seconds)
        assert command.collect(str(executable), False, now=lambda at=moment: at) == 1
        assert capsys.readouterr() == ("", skipped)
    assert not count.exists()
    assert (state / "metreo/antigravity/snapshot.json").read_bytes() == stored
    assert command.collect(str(executable), True, now=lambda: base) == 0
    assert len(count.read_text()) == 1
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert command.collect(None, True, now=lambda: base) == 1
    assert command.collect(str(executable), False, now=lambda: base + timedelta(seconds=30)) == 0
    assert len(count.read_text()) == 2


def test_absent_and_missing_listed_series_keep_previous_value_unavailable(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from metreo.interfaces.cli import antigravity as command

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    now = [datetime(2026, 1, 1, tzinfo=UTC)]

    def clock():
        return now[0]

    executable = tmp_path / "agy"
    fake_agy(executable, _body(0.5))
    assert command.collect(str(executable), True, now=clock) == 0
    first = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    now[0] += timedelta(seconds=1)
    assert command.collect(str(executable), True, now=clock) == 0
    listed = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": []}}})
    missing = tmp_path / "missing-series"
    fake_agy(missing, listed)
    now[0] += timedelta(seconds=1)
    assert command.collect(str(missing), True, now=clock) == 0
    snapshot = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert snapshot.status is CollectorStatus.WAITING
    assert snapshot.metrics[0].remaining_percent == first.metrics[0].remaining_percent
    assert snapshot.metrics[0].availability.value == "unavailable"
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    now[0] += timedelta(seconds=1)
    assert command.collect(None, True, now=clock) == 1
    absent = load_snapshot(state / "metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY)
    assert absent.status is CollectorStatus.ABSENT
    assert absent.metrics[0].availability.value == "unavailable"


def test_collection_lock_is_nonblocking_and_snapshot_lock_is_bounded(tmp_path, monkeypatch, capsys):
    import time
    from contextlib import contextmanager
    from datetime import UTC, datetime

    from metreo.storage import files

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    directory = state / "metreo/antigravity"
    files.ensure_private_dir(directory)
    with files.locked(directory / "collect.lock", time.monotonic() + 1):
        assert main(["antigravity", "collect", "--force"]) == 0
        assert not (directory / "snapshot.json").exists()
    # An occupied short snapshot lock returns a fixed state error without starting agy.
    import metreo.interfaces.cli.antigravity as command

    real_locked = files.locked
    assert command.LOCK_SECONDS == 5

    @contextmanager
    def lock_with_busy_snapshot(path, deadline):
        if path == directory / "snapshot.lock":
            assert 4.9 <= deadline - time.monotonic() <= 5.1
            raise files.LockTimeout
        with real_locked(path, deadline):
            yield

    monkeypatch.setattr(files, "locked", lock_with_busy_snapshot)
    executable = tmp_path / "agy"
    fake_agy(executable, _body())
    assert command.collect(str(executable), True, now=lambda: datetime.now(UTC)) == 1
    assert "não foi possível acessar o estado" in capsys.readouterr().err


def test_atomic_write_removes_leftovers_and_other_harness_state_is_unchanged(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from metreo.core.merge import CollectionResult, merge_snapshot
    from metreo.core.snapshot import (
        Availability,
        Blocking,
        CollectorStatus,
        Completeness,
        Harness,
        Precision,
        QuotaIdentity,
        QuotaMetric,
        Source,
        WindowKind,
    )
    from metreo.storage import files
    from metreo.storage.snapshots import save_snapshot

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    codex_dir = state / "metreo/codex_cli"
    files.ensure_private_dir(codex_dir)
    observed = datetime(2026, 1, 1, tzinfo=UTC)
    metric = QuotaMetric(
        identity=QuotaIdentity(
            harness=Harness.CODEX_CLI,
            limit_group="default",
            window="5h",
            window_kind=WindowKind.FIXED,
            window_duration=18000,
        ),
        remaining_percent=50,
        availability=Availability.AVAILABLE,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CODEX_APP_SERVER,
        blocking=Blocking.UNKNOWN,
        observed_at=observed,
    )
    codex = merge_snapshot(
        None,
        CollectionResult(
            harness=Harness.CODEX_CLI,
            status=CollectorStatus.OK,
            attempted_at=observed,
            generation=0,
            metrics=(metric,),
        ),
        observed,
    )
    codex_path = codex_dir / "snapshot.json"
    save_snapshot(codex_path, codex)
    original = codex_path.read_bytes()
    agy_dir = state / "metreo/antigravity"
    files.ensure_private_dir(agy_dir)
    (agy_dir / f"{files.TEMP_PREFIX}orphan").write_text("stale")
    executable = tmp_path / "agy"
    fake_agy(executable, _body())
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 0
    assert codex_path.read_bytes() == original
    assert not (agy_dir / f"{files.TEMP_PREFIX}orphan").exists()
    assert (agy_dir / "snapshot.json").exists()
    invalid = tmp_path / "invalid"
    fake_agy(invalid, "{invalid")
    assert main(["antigravity", "collect", "--agy", str(invalid), "--force"]) == 1
    assert codex_path.read_bytes() == original
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert main(["antigravity", "collect", "--force"]) == 1
    assert codex_path.read_bytes() == original
