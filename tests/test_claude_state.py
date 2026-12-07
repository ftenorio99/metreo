"""Estado em disco da captura: privacidade, permissões e concorrência (SPEC-5, CA14 e CA15)."""

import json
import os
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest

from metreo.collectors import claude_code
from metreo.interfaces.cli import claude
from metreo.storage import files

SECRET = "sk9Q7secretTOKEN123"


def payload(session: str, duration: int, window: str = "five_hour", used: float = 10) -> bytes:
    return json.dumps(
        {
            "session_id": session,
            "cost": {"total_api_duration_ms": duration},
            "rate_limits": {
                window: {"used_percentage": used, "resets_at": int(time.time()) + 3600}
            },
        }
    ).encode()


def statusline(sandbox) -> list[str]:
    return [
        sys.executable,
        *("-I", "-m", "metreo", "claude", "statusline"),
        *("--config-dir", str(sandbox.config), "--state-dir", str(sandbox.state)),
    ]


def capture(sandbox, data: bytes) -> None:
    result = subprocess.run(statusline(sandbox), input=data, capture_output=True, timeout=20)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")


def test_capture_keeps_no_other_field(sandbox) -> None:
    sandbox.install()
    session = f"{SECRET}-session"
    for duration in (1, 2):
        document = json.loads(payload(session, duration))
        document |= {
            "cwd": f"/{SECRET}/cwd",
            "transcript_path": f"/{SECRET}/conversa.jsonl",
            "model": {"id": SECRET},
            SECRET: SECRET,
        }
        document["cost"][SECRET] = SECRET
        document["rate_limits"][SECRET] = SECRET
        document["rate_limits"]["five_hour"][SECRET] = SECRET
        capture(sandbox, json.dumps(document).encode())
    stored = sandbox.capture.read_text()
    assert SECRET not in stored
    assert json.loads(stored)["windows"]["five_hour"]["used_percentage"] == 10


def test_private_permissions_with_open_umask(sandbox) -> None:
    previous = os.umask(0)
    try:
        sandbox.install()
        capture(sandbox, payload("a", 1))
    finally:
        os.umask(previous)
    directory = sandbox.state / "claude_code"
    for path in (sandbox.xdg, sandbox.state, directory):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700, path
    names = {path.name for path in directory.iterdir()}
    assert names == {"capture.json", "install.json", "install.lock", "capture.lock"}
    for path in directory.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path


@pytest.mark.parametrize("content", [b"{", b'{"version": 2}', b"null"])
def test_corrupt_capture_is_rewritten(sandbox, content) -> None:
    sandbox.install()
    sandbox.capture.write_bytes(content)
    (sandbox.capture.parent / ".metreo-tmp-sobra").write_text("x")
    capture(sandbox, payload("a", 1))
    assert len(claude_code.parse_state(sandbox.capture.read_bytes()).sessions) == 1
    assert list(sandbox.capture.parent.glob(".metreo-tmp-*")) == []


@pytest.mark.parametrize(
    "change",
    [
        {"windows": {"five_hour": {}}},
        {"failure": "timeout"},
        {"sessions": [{}]},
        {"drift_findings": [{"path": 1}]},
        {"version": True},
        {
            "windows": {
                "seven_day": {
                    "used_percentage": None,
                    "resets_at": None,
                    "captured_at": None,
                    "invalid": False,
                }
            }
        },
        {
            "windows": {
                "five_hour": {
                    "used_percentage": 1,
                    "resets_at": 1e300,
                    "captured_at": "2026-12-07T15:00:00+00:00",
                    "invalid": False,
                }
            }
        },
    ],
)
def test_structurally_invalid_state_is_corrupt(change) -> None:
    document = json.loads(claude_code.dump_state(claude_code.CaptureState("/c")))
    with pytest.raises(claude_code.CorruptState):
        claude_code.parse_state(json.dumps(document | change).encode())


def test_capture_in_progress_does_not_recreate_after_uninstall(sandbox, monkeypatch) -> None:
    sandbox.install()
    real_locked = files.locked

    def uninstall_first(path, deadline):
        # A desinstalação termina depois de a captura começar e antes de ela obter a trava.
        monkeypatch.setattr(files, "locked", real_locked)
        sandbox.uninstall()
        return real_locked(path, deadline)

    monkeypatch.setattr(files, "locked", uninstall_first)
    claude._capture(payload("a", 1), str(sandbox.config), sandbox.state, datetime.now(UTC))
    assert not sandbox.capture.exists()
    assert not sandbox.registry.exists()


def test_concurrent_captures_do_not_lose_windows(sandbox, monkeypatch) -> None:
    sandbox.install()
    names = {"a": "five_hour", "b": "seven_day"}
    for session, window in names.items():
        capture(sandbox, payload(session, 1, window))
    # Prazo folgado: o critério vale para quem obtém a trava a tempo.
    program = (
        "import sys; from metreo.interfaces.cli import claude; "
        "claude.CAPTURE_LOCK_SECONDS = 15; "
        "claude.statusline(sys.argv[1], sys.argv[2])"
    )
    for duration in range(2, 6):
        processes = []
        for session, window in names.items():
            process = subprocess.Popen(
                [sys.executable, "-c", program, str(sandbox.config), str(sandbox.state)],
                stdin=subprocess.PIPE,
            )
            process.stdin.write(payload(session, duration, window, used=duration))
            processes.append(process)
        for process in processes:
            process.stdin.close()
        for process in processes:
            assert process.wait(timeout=30) == 0
        state = claude_code.parse_state(sandbox.capture.read_bytes())
        assert {name: w.used_percentage for name, w in state.windows.items()} == {
            "five_hour": duration,
            "seven_day": duration,
        }
    assert claude.CAPTURE_LOCK_SECONDS == 0.2
