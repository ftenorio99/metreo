"""Ambiente temporário: nenhum teste toca nas configurações reais (SPEC-5, CA16)."""

import json
import os
import sys
from pathlib import Path

import pytest

from metreo.interfaces.cli.main import main
from metreo.interfaces.notifications import delivery

# Chave sintética dos alertas: já presente, para os processos de teste não a criarem.
FAKE_KEY = "5a" * 32


@pytest.fixture(scope="session")
def fake_vault_dir(tmp_path_factory) -> Path:
    """`secret-tool` falso: só conhece a chave do histórico; o resto é cofre indisponível."""
    directory = tmp_path_factory.mktemp("vault")
    tool = directory / "secret-tool"
    tool.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if 'history-hmac-v1' not in sys.argv:\n"
        "    sys.exit('cofre falso')\n"
        "if sys.argv[1] == 'lookup':\n"
        f"    print({FAKE_KEY!r})\n"
    )
    tool.chmod(0o755)
    return directory


@pytest.fixture(autouse=True)
def fake_vault(fake_vault_dir, monkeypatch) -> Path:
    """Nenhum teste alcança o cofre da máquina, nem pelos processos que abrir (#17, CA22).

    O `secret-tool` falso vai à frente no `PATH`, e o D-Bus aponta para um socket que não
    existe, o que também barra a sonda pela libsecret.
    """
    monkeypatch.setenv("PATH", f"{fake_vault_dir}:{os.environ.get('PATH', os.defpath)}")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={fake_vault_dir}/no-bus")
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    return fake_vault_dir


@pytest.fixture(autouse=True)
def isolated_fnm(monkeypatch) -> None:
    """A reserva do `fnm` nunca alcança o `codex` da máquina por estas variáveis (#89)."""
    monkeypatch.delenv("FNM_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)


class FakeNotifications:
    """No lugar do auxiliar: registra as chamadas; `failing` diz quais ações falham."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, float]] = []
        self.failing: set[str] = set()
        self.on_check = None

    def run(self, action: str, payload: bytes, timeout: float) -> bool:
        self.calls.append((action, payload, timeout))
        if action == "check" and self.on_check is not None:
            self.on_check()
        return action not in self.failing

    @property
    def actions(self) -> list[str]:
        return [action for action, _, _ in self.calls]

    @property
    def sent(self) -> list[dict]:
        return [m for action, data, _ in self.calls if action == "send" for m in json.loads(data)]


@pytest.fixture(autouse=True)
def notifications(monkeypatch) -> FakeNotifications:
    """Nenhum teste notifica de verdade (#68, CA17).

    Os processos que os testes abrem rodam o auxiliar real, sem D-Bus para alcançar.
    """
    fake = FakeNotifications()

    def run(action, payload, timeout):
        return fake.run(action, payload, timeout)

    monkeypatch.setattr(delivery, "run_backend", run)
    return fake


class Sandbox:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.home = root / "home"
        self.config = self.home / ".claude"
        self.config.mkdir(parents=True)
        self.xdg = root / "xdg"
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(self.config))
        monkeypatch.setenv("XDG_STATE_HOME", str(self.xdg))

    @property
    def settings_path(self) -> Path:
        return self.config / "settings.json"

    @property
    def state(self) -> Path:
        return self.xdg / "metreo"

    @property
    def registry(self) -> Path:
        return self.state / "claude_code" / "install.json"

    @property
    def capture(self) -> Path:
        return self.state / "claude_code" / "capture.json"

    @property
    def snapshot(self) -> Path:
        return self.state / "claude_code" / "snapshot.json"

    def write_settings(self, content: object) -> None:
        self.settings_path.write_text(json.dumps(content), encoding="utf-8")

    def settings(self) -> dict:
        return json.loads(self.settings_path.read_text(encoding="utf-8"))

    def command(self) -> str:
        return self.settings()["statusLine"]["command"]

    def run(self, action: str) -> tuple[int, str]:
        """Roda `metreo claude <ação>` e devolve o código e o stderr."""
        self.capsys.readouterr()
        code = main(["claude", action])
        captured = self.capsys.readouterr()
        self.output = captured.out + captured.err
        return code, captured.err

    def install(self) -> str:
        code, errors = self.run("install")
        assert code == 0, errors
        return errors

    def uninstall(self) -> str:
        code, errors = self.run("uninstall")
        assert code == 0, errors
        return errors

    def switch_profile(self, name: str) -> Path:
        profile = self.root / name
        profile.mkdir(exist_ok=True)
        self.config = profile
        self.monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
        return profile


@pytest.fixture
def sandbox(tmp_path, monkeypatch, capsys) -> Sandbox:
    return Sandbox(tmp_path, monkeypatch, capsys)
