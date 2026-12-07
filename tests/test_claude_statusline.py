"""Execução do comando instalado por `/bin/sh -c` (SPEC-5, CA7 a CA9)."""

import fcntl
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from metreo.collectors.claude_settings import render_command

# NUL, bytes que não são UTF-8, quebras finais e mais de 1 MB.
BINARY = b'{"a":1}\0\xff\xfe' + bytes(range(256)) * 4096 + b"\n\n\n"
SMALL = b'{"session_id":"s"}\n\n'


def run(command: str, data: bytes, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/bin/sh", "-c", command], input=data, capture_output=True, timeout=20, **kwargs
    )


def reading(sandbox) -> tuple[str, Path]:
    received = sandbox.root / "recebido"
    return f"cat > {shlex.quote(str(received))}", received


def install(sandbox, previous: str | None) -> str:
    if previous is not None:
        sandbox.write_settings({"statusLine": {"type": "command", "command": previous}})
    sandbox.install()
    return sandbox.command()


def with_python(sandbox, previous: str | None, python: str) -> str:
    """Comando instalado com outro executável no lugar do METREO."""
    sandbox.install()
    return render_command(python, str(sandbox.config), str(sandbox.state), previous)


def script(sandbox, body: str, interpreter: str = "/bin/sh", name: str = "fake") -> str:
    path = sandbox.root / name
    path.write_text(f"#!{interpreter}\n{body}\n")
    path.chmod(0o755)
    return str(path)


# CA7


@pytest.mark.parametrize("data", [BINARY, SMALL])
def test_previous_receives_the_same_bytes_and_columns(sandbox, data) -> None:
    previous, received = reading(sandbox)
    command = install(sandbox, previous + '; printf "%s" "$COLUMNS"; echo erro >&2; exit 7')
    result = run(command, data, env={**os.environ, "COLUMNS": "123"})
    assert received.read_bytes() == data
    assert (result.stdout, result.stderr, result.returncode) == (b"123", b"erro\n", 7)


@pytest.mark.parametrize(
    ("previous", "output"),
    [
        ("printf pronto", b"pronto"),
        ("yes | head -n1", b"y\n"),
        ("echo um\necho dois # fim", b"um\ndois\n"),
        ("# só comentário", b""),
    ],
)
def test_previous_that_does_not_read(sandbox, previous, output) -> None:
    command = install(sandbox, previous)
    result = run(command, BINARY)
    assert (result.stdout, result.stderr, result.returncode) == (output, b"", 0)


def test_python_path_with_space_and_apostrophe(sandbox) -> None:
    record = sandbox.root / "rodou"
    python = script(sandbox, f"cat >/dev/null; : > {record}", name="o py'thon")
    previous, received = reading(sandbox)
    result = run(with_python(sandbox, previous, python), SMALL)
    assert record.exists()
    assert received.read_bytes() == SMALL
    assert result.returncode == 0


def test_fake_package_in_the_current_directory_is_ignored(sandbox) -> None:
    command = install(sandbox, "printf ok")
    fake = sandbox.root / "projeto" / "metreo"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("raise SystemExit('falso')")
    marker = sandbox.root / "falso"
    (fake / "__main__.py").write_text(f"open({str(marker)!r}, 'w')")
    payload = {"session_id": "s", "cost": {"total_api_duration_ms": 1}}
    result = run(command, json.dumps(payload).encode(), cwd=fake.parent)
    assert (result.stdout, result.stderr) == (b"ok", b"")
    assert not marker.exists()
    assert sandbox.capture.exists()


# CA8


def failing_python(sandbox, failure: str) -> str:
    if failure == "missing":
        return str(sandbox.root / "inexistente")
    if failure == "not-importable":
        return script(sandbox, f'exec {sys.executable} -c "import pacote_inexistente"')
    if failure == "exits-without-reading":
        return script(sandbox, "exit 3")
    if failure == "partial-read-then-dies":
        return script(sandbox, "head -c 5 >/dev/null; exit 1")
    return script(sandbox, "head -c 5 >/dev/null; kill -9 $$")


@pytest.mark.parametrize("data", [BINARY, SMALL])
@pytest.mark.parametrize(
    "failure",
    ["missing", "not-importable", "exits-without-reading", "partial-read-then-dies", "sigkill"],
)
def test_input_survives_metreo_failures(sandbox, failure, data) -> None:
    previous, received = reading(sandbox)
    command = with_python(sandbox, previous, failing_python(sandbox, failure))
    result = run(command, data)
    assert received.read_bytes() == data
    assert (result.stdout, result.stderr, result.returncode) == (b"", b"", 0)


@pytest.mark.parametrize("tee", ["/inexistente/tee", "no-p"])
def test_input_survives_without_tee(sandbox, tee) -> None:
    if tee == "no-p":
        tee = script(sandbox, "exit 1", name="tee-sem-p")
    previous, received = reading(sandbox)
    command = install(sandbox, previous).replace("/usr/bin/tee", tee)
    result = run(command, BINARY)
    assert received.read_bytes() == BINARY
    assert (result.stdout, result.stderr, result.returncode) == (b"", b"", 0)
    # Sem o `tee`, o METREO recebe stdin vazio e não altera a captura.
    assert not sandbox.capture.exists()


@pytest.mark.parametrize("case", ["empty", "not-json", "read-only-state", "other-profile"])
def test_input_survives_capture_edge_cases(sandbox, monkeypatch, case) -> None:
    previous, received = reading(sandbox)
    command = install(sandbox, previous)
    data = {"empty": b"", "not-json": b"nada\n"}.get(case, SMALL)
    environment = dict(os.environ)
    if case == "read-only-state":
        (sandbox.state / "claude_code").chmod(0o500)
        (sandbox.state / "claude_code" / "capture.lock").chmod(0o400)
    if case == "other-profile":
        environment["CLAUDE_CONFIG_DIR"] = str(sandbox.root)
        data = b"nada"
    try:
        result = run(command, data, env=environment)
    finally:
        (sandbox.state / "claude_code").chmod(0o700)
    assert received.read_bytes() == data
    assert (result.stdout, result.stderr, result.returncode) == (b"", b"", 0)
    assert sandbox.capture.exists() == (case == "not-json")


def test_command_left_after_uninstall_writes_nothing(sandbox) -> None:
    command = install(sandbox, "printf ok")
    sandbox.uninstall()
    assert run(command, b"nada").stdout == b"ok"
    assert not sandbox.capture.exists()


def test_without_previous_there_is_no_output(sandbox) -> None:
    command = install(sandbox, None)
    for candidate in (command, command.replace(sys.executable, str(sandbox.root / "nada"))):
        result = run(candidate, BINARY)
        assert (result.stdout, result.stderr, result.returncode) == (b"", b"", 0)


def test_without_previous_it_captures(sandbox) -> None:
    command = install(sandbox, None)
    run(command, b"nada")
    assert json.loads(sandbox.capture.read_text())["failure"] == "invalid_response"


# CA9


@pytest.mark.parametrize("data", [BINARY, SMALL])
@pytest.mark.parametrize(
    "body",
    ["time.sleep(30)", "sys.stdin.buffer.read(); time.sleep(30)"],
    ids=["hangs-without-reading", "hangs-after-reading"],
)
def test_input_survives_timeouts(sandbox, body, data) -> None:
    python = script(sandbox, f"import sys, time\n{body}", interpreter=sys.executable)
    previous, received = reading(sandbox)
    command = with_python(sandbox, previous, python)
    started = time.monotonic()
    result = run(command, data)
    assert time.monotonic() - started < 3
    assert received.read_bytes() == data
    assert (result.stdout, result.stderr, result.returncode) == (b"", b"", 0)


def test_busy_capture_lock_discards_the_capture(sandbox) -> None:
    previous, received = reading(sandbox)
    command = install(sandbox, previous)
    lock = sandbox.state / "claude_code" / "capture.lock"
    descriptor = os.open(lock, os.O_RDWR)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    try:
        started = time.monotonic()
        run(command, b"nada")
        assert time.monotonic() - started < 3
    finally:
        os.close(descriptor)
    assert received.read_bytes() == b"nada"
    assert not sandbox.capture.exists()
