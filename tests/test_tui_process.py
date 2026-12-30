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
from opencode_fakes import SENTINEL, SecretTool, process_gone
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
    def __init__(self, env: dict, argv: tuple[str, ...] = ("tui",), cwd=None) -> None:
        self.master, self.slave = pty.openpty()
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 120, 0, 0))
        self.before = termios.tcgetattr(self.slave)
        self.output = b""
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-m", "metreo", *argv],
            env=env,
            cwd=cwd,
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
        "claude": False,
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


# --- tela de configurações (issue #69) ---------------------------------------------------

DOWN = "\x1b[B"
VAULT_STATUS = "chave no cofre de segredos"


class Settings:
    """A TUI num pty, com um `secret-tool` falso só para a chave do OpenCode Go."""

    def __init__(self, environment, *, slow=("store", "clear"), extra=None) -> None:
        self.environment = environment
        root = environment.root
        self.work = root / "work"
        self.work.mkdir()
        fakes = {}
        for name, sleep in (("fast", 0.0), ("slow", 30.0)):
            directory = root / name
            directory.mkdir()
            fakes[name] = SecretTool(directory)
            fakes[name].log = root / "secret-tool.log"
            fakes[name].setup(stdout=b"sk-guardada\n", sleep=sleep)
        self.tool = fakes["fast"]
        dispatcher = root / "bin" / "secret-tool"
        dispatcher.write_text(
            f"#!{sys.executable} -I\n"
            "import os, sys\n"
            "if 'opencode-go' not in sys.argv:\n"
            "    sys.exit('cofre falso')\n"
            f"tool = {str(fakes['slow'].path)!r} if sys.argv[1] in {slow!r} "
            f"else {str(fakes['fast'].path)!r}\n"
            "os.execv(tool, [tool, *sys.argv[1:]])\n"
        )
        dispatcher.chmod(0o755)
        env = {k: v for k, v in environment.env.items() if k != ENV_VAR} | (extra or {})
        self.terminal = Terminal(env, cwd=self.work)

    def open(self) -> None:
        self.terminal.wait_until(lambda: "c configurar" in self.terminal.text())
        self.terminal.press("c")
        self.terminal.wait_until(lambda: "Alterar o limiar" in self.terminal.text())

    def see(self, piece: str, start: int = 0) -> None:
        self.terminal.wait_until(lambda: piece in self.terminal.text(start))

    def send(self, *keys: str) -> None:
        for key in keys:
            self.terminal.press(key)
            # Um `Esc` colado à tecla seguinte seria lido como uma sequência só.
            self.wait(0.3)

    def wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.terminal.pump()

    def call(self, action: str) -> dict:
        def found():
            return [c for c in self.tool.calls() if c["argv"][0] == action]

        self.terminal.wait_until(found)
        return found()[0]

    def leave(self, action) -> None:
        if action in ("q", "\x03"):
            self.terminal.press(action)
        else:
            self.terminal.process.send_signal(action)

    def finish(self, action) -> tuple[int, float]:
        started = time.monotonic()
        self.leave(action)
        return self.terminal.exit_code(), time.monotonic() - started


@pytest.fixture
def settings(environment):
    opened = []

    def build(**kwargs) -> Settings:
        opened.append(Settings(environment, **kwargs))
        return opened[-1]

    yield build
    for each in opened:
        each.terminal.close()
        for call in each.tool.calls():
            if alive(call["pid"]):
                os.kill(call["pid"], signal.SIGKILL)
    if environment.pid_file.exists():
        for pid in map(int, environment.pid_file.read_text().split()):
            if alive(pid):
                os.kill(pid, signal.SIGKILL)


def parent(pid: int) -> int:
    with open(f"/proc/{pid}/stat") as handle:
        return int(handle.read().rsplit(")", 1)[1].split()[1])


def settings_file(environment):
    directory = environment.state / "alerts"
    files.ensure_private_dir(environment.state)
    files.ensure_private_dir(directory)
    return directory / "settings.json"


ENDINGS = [("q", 0), ("\x03", 0), (signal.SIGTERM, 143), (signal.SIGHUP, 129)]


@pytest.mark.parametrize(("action", "expected"), ENDINGS)
@pytest.mark.parametrize("operation", ["lookup", "store", "clear"])
def test_leaving_with_a_slow_secret_tool_leaves_nothing_alive(
    settings, action, expected, operation
) -> None:
    """Issue #69, CA17."""
    tui = settings(slow=(operation,))
    tui.open()
    if operation == "store":
        tui.send(DOWN, DOWN, "\r", "sk-nova", "\r")
    elif operation == "clear":
        tui.send(DOWN, DOWN, DOWN, "\r", "s")
    call = tui.call(operation)
    command = parent(call["pid"])

    code, seconds = tui.finish(action)

    assert code == expected and seconds < 6.5
    assert process_gone(call["pid"]) and process_gone(command)
    assert b"\x1b[?1049l" in tui.terminal.output
    assert termios.tcgetattr(tui.terminal.slave) == tui.terminal.before


@pytest.mark.parametrize("debug", [False, True])
def test_the_typed_key_stays_out_of_screen_processes_and_files(environment, settings, debug):
    """Issue #69, CA18."""
    log = environment.root / "textual.log"
    extra = {
        "TEXTUAL": "debug,devtools",
        "TEXTUAL_DEBUG": "1",
        "TEXTUAL_LOG": str(log),
    }
    tui = settings(slow=(), extra=extra if debug else None)
    tui.open()
    paste = f"\x1b[200~{SENTINEL}\x1b[201~"
    tui.send(DOWN, DOWN, "\r", SENTINEL, "\x1b")  # digitada e cancelada
    tui.see("nada foi alterado")
    tui.send("\r", paste, "\r")  # colada e gravada
    tui.see("chave gravada no cofre de segredos")
    tui.send("\r", paste)  # colada e abandonada ao sair

    code, _ = tui.finish(signal.SIGTERM)

    assert code == 143
    secret = SENTINEL.encode()
    assert SENTINEL not in tui.terminal.text()
    assert secret not in tui.terminal.output
    assert b"\x1b]52;" not in tui.terminal.output
    for call in tui.tool.calls():
        assert SENTINEL not in " ".join(call["argv"])
        assert SENTINEL not in " ".join(call["env"].values())
    assert not log.exists() and not list(environment.root.rglob("keys.log"))
    for path in environment.root.rglob("*"):
        if path.is_file() and path != tui.tool.log:
            assert secret not in path.read_bytes(), path
    assert SENTINEL in tui.tool.entries("stdin")


def test_the_key_process_has_no_key_in_its_arguments_or_environment(settings) -> None:
    """Issue #69, CA18."""
    tui = settings(slow=("store",))
    tui.open()
    tui.send(DOWN, DOWN, "\r", SENTINEL, "\r")
    command = parent(tui.call("store")["pid"])
    for pid in (command, tui.terminal.process.pid):
        for name in ("cmdline", "environ"):
            with open(f"/proc/{pid}/{name}", "rb") as handle:
                assert SENTINEL.encode() not in handle.read()

    assert tui.finish("q")[0] == 0


@pytest.mark.parametrize("released", [True, False])
def test_saving_the_threshold_waits_for_the_lock(environment, settings, released) -> None:
    """Issue #69, CA10: trava de outro processo, liberada antes ou depois de 5 s."""
    path = settings_file(environment)
    before = b'{"schema_version": 1, "entries": [{"deficit_threshold": 10}]}\n'
    path.write_bytes(before)
    tui = settings()
    tui.open()
    with files.locked(path.parent / "settings.lock", time.monotonic()):
        tui.send("\r", "7", "\r")
        tui.see("gravando o limiar")
        if not released:
            tui.see("estado ocupado por outro processo")
            assert path.read_bytes() == before
    if released:
        tui.see("vale na próxima coleta")
        assert b'"deficit_threshold": 7.0' in path.read_bytes()

    assert tui.finish("q")[0] == 0


@pytest.mark.parametrize(("action", "expected"), ENDINGS)
def test_leaving_while_saving_the_threshold(environment, settings, action, expected) -> None:
    """Issue #69, CA10."""
    path = settings_file(environment)
    before = b'{"schema_version": 1, "entries": [{"deficit_threshold": 10}]}\n'
    path.write_bytes(before)
    tui = settings()
    tui.open()
    with files.locked(path.parent / "settings.lock", time.monotonic()):
        tui.send("\r", "7", "\r")
        tui.see("gravando o limiar")

        code, seconds = tui.finish(action)

    assert code == expected and seconds < 6.5
    assert path.read_bytes() == before


@pytest.mark.parametrize(("action", "expected"), ENDINGS)
def test_leaving_waits_for_the_threshold_to_be_saved(
    environment, settings, action, expected
) -> None:
    """Issue #83, CA3: a trava é liberada depois do pedido de saída e antes dos 5 s."""
    path = settings_file(environment)
    path.write_bytes(b'{"schema_version": 1, "entries": [{"deficit_threshold": 10}]}\n')
    tui = settings()
    tui.open()
    with files.locked(path.parent / "settings.lock", time.monotonic()):
        tui.send("\r", "7", "\r")
        tui.see("gravando o limiar")
        tui.leave(action)
        tui.wait(1.5)
        assert tui.terminal.process.poll() is None

    assert tui.terminal.exit_code() == expected
    assert b'"deficit_threshold": 7.0' in path.read_bytes()
