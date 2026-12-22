"""`metreo tui` num pty de verdade (issue #11), com `codex` falso e lento e sem rede."""

import fcntl
import os
import pty
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
from datetime import UTC, datetime

import pytest

from metreo.collectors.opencode_go import ENV_VAR
from metreo.core.snapshot import Harness
from metreo.interfaces.tui.collection import SHUTDOWN_SECONDS, Collections
from metreo.storage import files
from metreo.storage.snapshots import save_snapshot
from test_status_cli import ACCOUNT, metric, snapshot

KEY = "sk-sintetica-9Q7xTOKEN"
_ANSI = re.compile(rb"\x1b\[[0-9;?<>=$]*[a-zA-Z~]|\x1b\][^\x07]*\x07|\x1b[=>()][0-9A-Za-z]?")


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


class Environment:
    def __init__(self, root) -> None:
        self.root = root
        self.state = root / "xdg" / "metreo"
        self.pid_file = root / "codex.pid"
        bin_dir = root / "bin"
        bin_dir.mkdir()
        codex = bin_dir / "codex"
        codex.write_text(
            f"#!{sys.executable}\n"
            "import os, time\n"
            f"open({str(self.pid_file)!r}, 'w').write(f'{{os.getpid()}} {{os.getppid()}}')\n"
            "time.sleep(30)\n"
        )
        codex.chmod(0o755)
        # Sem `secret-tool` no PATH: nenhum teste toca no cofre real.
        self.env = {
            "PATH": str(bin_dir),
            "HOME": str(root / "home"),
            "XDG_STATE_HOME": str(root / "xdg"),
            "TERM": "xterm-256color",
            ENV_VAR: KEY,
            # Porta sem serviço: a consulta de saúde que o painel dispara não sai para a rede.
            "https_proxy": "http://127.0.0.1:9",
        }

    def seed_opencode(self) -> None:
        """Leitura recém-gravada: o coletor do OpenCode Go pula e não acessa a rede."""
        now = datetime.now(UTC)
        harness = Harness.OPENCODE_GO
        directory = self.state / harness.value
        files.ensure_private_dir(directory)
        stored = snapshot(harness, metric(harness, account=ACCOUNT, now=now), now=now)
        save_snapshot(directory / "snapshot.json", stored)


class Terminal:
    def __init__(self, env: dict, argv: tuple[str, ...] = ("tui",)) -> None:
        self.master, self.slave = pty.openpty()
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 120, 0, 0))
        self.before = termios.tcgetattr(self.slave)
        self.output = b""
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-m", "metreo", *argv],
            env=env,
            stdin=self.slave,
            stdout=self.slave,
            stderr=self.slave,
            start_new_session=True,
        )

    def pump(self, seconds: float = 0.05) -> None:
        if select.select([self.master], [], [], seconds)[0]:
            self.output += os.read(self.master, 65536)

    def wait_until(self, condition, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < deadline, self.text()[-3000:]
            self.pump()

    def text(self, start: int = 0) -> str:
        return _ANSI.sub(b"", self.output[start:]).decode(errors="replace")

    def press(self, key: str) -> None:
        os.write(self.master, key.encode())

    def exit_code(self, timeout: float = 15) -> int:
        self.wait_until(lambda: self.process.poll() is not None, timeout)
        self.pump()
        return self.process.returncode

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        os.close(self.master)
        os.close(self.slave)


@pytest.fixture
def environment(tmp_path):
    env = Environment(tmp_path)
    env.seed_opencode()
    return env


@pytest.fixture
def terminal(environment):
    opened = Terminal(environment.env)
    yield opened
    opened.close()
    if environment.pid_file.exists():
        for pid in map(int, environment.pid_file.read_text().split()):
            if alive(pid):
                os.kill(pid, signal.SIGKILL)


def codex_pids(terminal, environment) -> list[int]:
    """Espera a coleta lenta começar; devolve o `codex` falso e o coletor."""
    terminal.wait_until(lambda: environment.pid_file.exists() and environment.pid_file.read_text())
    return [int(pid) for pid in environment.pid_file.read_text().split()]


def assert_cleaned_up(terminal, environment, pids) -> None:
    assert not any(alive(pid) for pid in pids)
    lock = environment.state / "codex_cli" / "collect.lock"
    with files.locked(lock, time.monotonic()):
        pass
    assert b"\x1b[?1049l" in terminal.output
    assert termios.tcgetattr(terminal.slave) == terminal.before


def test_opens_with_stored_state_and_answers_keys_while_collecting(environment, terminal) -> None:
    """CA1, CA11, CA15 e CA17: painel, teclas durante a coleta, `q` e chave fora de tudo."""
    pids = codex_pids(terminal, environment)
    names = ("1 Claude Code", "2 Codex CLI", "3 Antigravity", "4 OpenCode Go")
    terminal.wait_until(lambda: all(name in terminal.text() for name in names))
    terminal.wait_until(lambda: "coletando…" in terminal.text() and "42%" in terminal.text())
    text = terminal.text()
    assert [text.index(name) for name in names] == sorted(text.index(name) for name in names)
    assert alive(pids[0])

    mark = len(terminal.output)
    started = time.monotonic()
    terminal.press("2")
    terminal.wait_until(lambda: "▶" in terminal.text(mark), timeout=1)
    assert time.monotonic() - started < 1

    for pid in pids:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            assert KEY.encode() not in handle.read()
    terminal.press("q")
    assert terminal.exit_code() == 0
    assert_cleaned_up(terminal, environment, pids)
    assert KEY not in terminal.text()
    for path in environment.root.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path


@pytest.mark.parametrize(
    ("action", "expected"),
    [("ctrl+c", 0), (signal.SIGTERM, 143), (signal.SIGHUP, 129)],
)
def test_ctrl_c_and_signals_end_the_collections(environment, terminal, action, expected) -> None:
    """CA15 e CA16."""
    pids = codex_pids(terminal, environment)
    terminal.wait_until(lambda: "coletando…" in terminal.text())
    if action == "ctrl+c":
        terminal.press("\x03")
    else:
        terminal.process.send_signal(action)

    assert terminal.exit_code() == expected
    assert_cleaned_up(terminal, environment, pids)


def test_closed_terminal_still_ends_with_the_hangup_code(environment, terminal) -> None:
    """CA16: com o terminal já fechado, o código continua 129 e as coletas terminam."""
    pids = codex_pids(terminal, environment)
    terminal.wait_until(lambda: "coletando…" in terminal.text())
    os.close(terminal.master)
    terminal.master = os.open(os.devnull, os.O_RDONLY)  # o `close` da fixture fecha este
    terminal.process.send_signal(signal.SIGHUP)

    assert terminal.process.wait(15) == 129
    assert not any(alive(pid) for pid in pids)


@pytest.mark.parametrize("piped", ["stdin", "stdout", "stderr"])
def test_requires_an_interactive_terminal(environment, piped) -> None:
    """CA2: sai com 1 sem iniciar coleta."""
    master, slave = pty.openpty()
    streams = {name: slave for name in ("stdin", "stdout", "stderr")}
    streams[piped] = subprocess.PIPE
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-m", "metreo", "tui"], env=environment.env, **streams
        )
        _, errors = process.communicate(input=b"" if piped == "stdin" else None, timeout=30)
        if piped != "stderr":
            errors = os.read(master, 4096)
    finally:
        os.close(master)
        os.close(slave)

    assert process.returncode == 1
    assert errors.decode().strip() == "metreo: a TUI precisa de um terminal interativo"
    assert not (environment.state / "codex_cli").exists()


def test_key_reaches_only_the_opencode_go_collection() -> None:
    """CA17: a variável sai do ambiente das outras coletas e não vai no `argv`."""
    calls = {}

    def spawn(argv, **kwargs):
        calls[argv[-2]] = (argv, kwargs["env"])

    Collections(spawn, {ENV_VAR: KEY, "PATH": "/x"}).start_all()

    assert {name: ENV_VAR in env for name, (_, env) in calls.items()} == {
        "codex": False,
        "antigravity": False,
        "opencode-go": True,
    }
    assert all(env["PATH"] == "/x" for _, env in calls.values())
    assert not any(KEY in word for argv, _ in calls.values() for word in argv)


def test_health_query_gets_no_key_and_ends_with_sigterm(tmp_path) -> None:
    """Issue #15, CA19: processo de verdade, preso num proxy que nunca responde."""
    calls = []

    def spawn(argv, **kwargs):
        calls.append((kwargs, subprocess.Popen(argv, **kwargs)))
        return calls[-1][1]

    with socket.create_server(("127.0.0.1", 0)) as proxy:
        proxy.settimeout(20)
        environ = {
            "PATH": str(tmp_path),
            "HOME": str(tmp_path),
            "XDG_STATE_HOME": str(tmp_path),
            "https_proxy": f"http://127.0.0.1:{proxy.getsockname()[1]}",
            ENV_VAR: KEY,
        }
        collections = Collections(spawn, environ)
        collections.start_health()
        connection, _ = proxy.accept()  # a consulta está em andamento
        with connection:
            ((kwargs, child),) = calls
            assert ENV_VAR not in kwargs["env"]
            assert kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
            with open(f"/proc/{child.pid}/environ", "rb") as handle:
                assert KEY.encode() not in handle.read()
            started = time.monotonic()
            collections.wait()

    assert child.poll() == 143
    assert time.monotonic() - started < SHUTDOWN_SECONDS


@pytest.mark.parametrize(
    "argv",
    [
        ["--version"],
        ["status"],
        ["status", "--json"],
        ["status", "--statusline"],
        ["status", "--tmux"],
        ["codex", "collect"],
        ["antigravity", "collect"],
        ["opencode-go", "collect"],
    ],
)
def test_other_commands_do_not_import_textual(tmp_path, argv) -> None:
    """CA19."""
    code = (
        "import sys; from metreo.interfaces.cli.main import main; "
        f"main({argv!r}); sys.exit(3 if 'textual' in sys.modules else 0)"
    )
    env = {"PATH": str(tmp_path), "HOME": str(tmp_path), "XDG_STATE_HOME": str(tmp_path)}
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], env=env, capture_output=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
