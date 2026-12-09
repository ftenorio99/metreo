"""Integração isolada da CLI Antigravity (SPEC-7)."""

import json
import stat
import sys
from pathlib import Path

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


def test_missing_executable_records_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert main(["antigravity", "collect", "--force"]) == 1
    snapshot = load_snapshot(
        tmp_path / "state/metreo/antigravity/snapshot.json", Harness.ANTIGRAVITY
    )
    assert snapshot is not None and snapshot.status is CollectorStatus.ABSENT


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
        f"'cwd': os.getcwd(), 'env': dict(os.environ)}}))\n",
    )
    assert main(["antigravity", "collect", "--agy", str(executable), "--force"]) == 0
    recorded = json.loads(capture.read_text())
    assert recorded["argv"] == ["usage", "--json"]
    assert recorded["cwd"].endswith("metreo/antigravity")
    assert "SYNTHETIC_SECRET" not in recorded["env"]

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
