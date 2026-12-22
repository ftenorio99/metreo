"""Ambiente temporário: nenhum teste toca nas configurações reais (SPEC-5, CA16)."""

import json
from pathlib import Path

import pytest

from metreo.interfaces.cli.main import main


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
