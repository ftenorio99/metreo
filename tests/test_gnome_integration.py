"""O indicador com o Python base, o cofre falso e sem `gi` (issue #67)."""

import ast
import os
import socket
import subprocess
import sys
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest

from metreo.intelligence.alerts import evaluate_incidents, evaluate_quota
from metreo.interfaces.cli.main import main
from metreo.interfaces.gnome import menu
from metreo.interfaces.gnome.state import StateReader
from metreo.storage import alerts, files
from test_alert_storage import write_health
from test_alerts_cli import seed

SRC = Path(__file__).resolve().parent.parent / "src"
GNOME = SRC / "metreo" / "interfaces" / "gnome"
ENTRY = GNOME / "__main__.py"
CRITICAL = "✖ franquia crítica · Codex CLI · janela 5h"
NO_KEY = "! alertas de franquia indisponíveis: chave indisponível no cofre de segredos"


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return files.state_dir()


@pytest.fixture
def evaluated(state) -> Path:
    """Estado com um alerta de franquia e um de incidente, gravados com a chave falsa."""
    seed(state)
    write_health(state, datetime.now(UTC))
    alerts.refresh(evaluate_quota, evaluate_incidents, partial(datetime.now, UTC))
    return state


@pytest.fixture
def no_key(tmp_path, monkeypatch) -> None:
    """Item ausente: o `secret-tool` sai com 1 em silêncio."""
    directory = tmp_path / "empty-vault"
    directory.mkdir()
    tool = directory / "secret-tool"
    tool.write_text("#!/bin/sh\nexit 1\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")


_READ = """
import sys
sys.path.append(sys.argv[1])
from metreo.interfaces.gnome import menu, state
reader = state.StateReader()
for item in menu.build(reader.read(reader.plan())).items:
    if item.visible:
        print(item.text)
"""


def read_in_base_python() -> list[str]:
    """Como o indicador real: sem o METREO instalado, só a raiz do pacote em `sys.path`."""
    base = sys._base_executable
    bare = subprocess.run([base, "-I", "-c", "import metreo"], capture_output=True)
    assert bare.returncode != 0
    done = subprocess.run(
        [base, "-I", "-c", _READ, str(SRC)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_quota_alerts_appear_without_metreo_installed(evaluated) -> None:
    """CA8."""
    lines = read_in_base_python()
    assert CRITICAL in lines and NO_KEY not in lines


def test_absent_key_without_metreo_installed_keeps_the_rest(evaluated, no_key) -> None:
    """CA8: a sonda do cofre falha nesse interpretador e vira chave indisponível."""
    lines = read_in_base_python()
    assert NO_KEY in lines and CRITICAL not in lines
    assert any(line.startswith("◆ incidente · OpenAI") for line in lines)
    assert any(line.startswith("● Codex CLI · ") for line in lines)


def content(root: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(root)): None if path.is_dir() else path.read_bytes()
        for path in root.rglob("*")
    }


@pytest.fixture
def processes(monkeypatch) -> list[list[str]]:
    """Registra os processos abertos e barra a rede."""
    opened = []
    original = subprocess.Popen

    class Recording(original):
        def __init__(self, arguments, *args, **kwargs) -> None:
            opened.append(list(arguments))
            super().__init__(arguments, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("usou a rede"))
    return opened


def cycle(reader: StateReader) -> None:
    menu.build(reader.read(reader.plan()))


def test_a_full_cycle_writes_nothing_and_only_looks_up_the_key(evaluated, processes) -> None:
    """CA13."""
    (evaluated / "history-key.lock").unlink()
    before = content(evaluated)
    reader = StateReader()
    cycle(reader)
    after = content(evaluated)
    after.pop("history-key.lock", None)
    assert after == before
    assert [Path(p[0]).name for p in processes] == ["secret-tool"]
    assert processes[0][1] == "lookup"
    processes.clear()
    cycle(reader)
    assert processes == []


def test_absent_key_opens_one_probe_and_creates_no_key(evaluated, no_key, processes) -> None:
    """CA13."""
    before = content(evaluated)
    cycle(StateReader())
    after = content(evaluated)
    after.pop("history-key.lock", None)
    before.pop("history-key.lock", None)
    assert after == before
    assert [p[1] for p in processes] == ["lookup", "-P"]
    assert processes[1][:5] == [sys.executable, "-P", "-m", "metreo.secret_store", "probe"]


def test_without_a_state_directory_nothing_is_created(state, processes) -> None:
    """CA13."""
    cycle(StateReader())
    assert not state.exists() and processes == []


# --- início sem o que o indicador precisa ------------------------------------------------

_FAKE_GI = """
import types
gi = types.ModuleType("gi")
repository = types.ModuleType("gi.repository")

def require_version(name, version):
    if name in MISSING:
        raise ValueError(name)

class Bus:
    def call_sync(self, *args):
        return types.SimpleNamespace(unpack=lambda: (3,))

gi.require_version = require_version
repository.Gtk = repository.AyatanaAppIndicator3 = None
repository.Gdk = types.SimpleNamespace(
    Display=types.SimpleNamespace(get_default=lambda: DISPLAY)
)
repository.Gio = types.SimpleNamespace(
    bus_get_sync=lambda *a: Bus(),
    BusType=types.SimpleNamespace(SESSION=1),
    DBusCallFlags=types.SimpleNamespace(NONE=0),
)
repository.GLib = types.SimpleNamespace(
    Variant=lambda *a: None, VariantType=lambda *a: None, Error=RuntimeError
)
sys.modules["gi"] = gi
sys.modules["gi.repository"] = gi.repository = repository
"""


def start(setup: str) -> subprocess.CompletedProcess:
    code = (
        "import runpy, sys\n"
        "path = sys.argv.pop(1)\n"
        f"{setup}\n"
        "runpy.run_path(path, run_name='__main__')\n"
    )
    command = [sys._base_executable, "-I", "-c", code, str(ENTRY), "--python", sys.executable]
    return subprocess.run(command, capture_output=True, text=True, timeout=60)


def fake_gi(missing=(), display="tela") -> str:
    return f"MISSING = {tuple(missing)!r}\nDISPLAY = {display!r}\n{_FAKE_GI}"


@pytest.mark.parametrize(
    ("setup", "cause", "packages"),
    [
        ("sys.version_info = (3, 13, 0)", "Python 3.14", False),
        ("sys.modules['gi'] = None", "`gi`", True),
        (fake_gi(missing=["Gtk"]), "GTK 3", True),
        (fake_gi(missing=["AyatanaAppIndicator3"]), "AyatanaAppIndicator3", True),
        (fake_gi(display=None), "sessão gráfica", False),
    ],
)
def test_exits_1_with_the_cause_and_no_traceback(setup, cause, packages) -> None:
    """CA18."""
    done = start(setup)
    assert done.returncode == 1 and "Traceback" not in done.stderr
    assert cause in done.stderr and "`metreo tui` ou `metreo status`" in done.stderr
    apt = "sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1"
    assert (apt in done.stderr) is packages


def test_second_indicator_warns_and_exits_0() -> None:
    """CA17."""
    done = start(fake_gi())
    assert (done.returncode, done.stderr) == (0, "metreo: o indicador já está aberto\n")


def test_entry_keeps_a_syntax_old_pythons_accept() -> None:
    """CA18."""
    ast.parse(ENTRY.read_text(encoding="utf-8"), feature_version=(3, 8))


def test_command_runs_the_entry_with_the_system_python(monkeypatch) -> None:
    """CA18."""
    calls = []
    monkeypatch.setattr(os, "execv", lambda path, argv: calls.append((path, argv)))
    main(["indicator"])
    path, argv = calls[0]
    assert path == "/usr/bin/python3"
    assert argv == [path, "-I", str(ENTRY), "--python", sys.executable]


def test_command_without_the_system_python_says_so(monkeypatch, capsys) -> None:
    """CA18."""

    def missing(path, argv):
        raise FileNotFoundError(path)

    monkeypatch.setattr(os, "execv", missing)
    assert main(["indicator"]) == 1
    errors = capsys.readouterr().err
    assert "/usr/bin/python3" in errors and "metreo status" in errors


def test_cli_and_indicator_modules_work_without_gi(state) -> None:
    """CA20."""
    code = (
        "import sys; sys.modules['gi'] = None\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from metreo.interfaces.gnome import backend, indicator, menu, state, terminal\n"
        "import metreo.interfaces.tui.app\n"
        "from metreo.interfaces.cli.main import main\n"
        "raise SystemExit(main([]) or main(['status']))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(SRC)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
