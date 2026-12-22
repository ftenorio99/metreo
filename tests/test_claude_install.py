"""Instalação e desinstalação da captura do Claude Code (SPEC-5, CA1 a CA6)."""

import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from metreo.collectors import claude_code
from metreo.collectors.claude_settings import parse_command, render_command
from metreo.interfaces.cli import claude

PREVIOUS = "printf '%s' ok"
SECRET = "sk9Q7secretTOKEN123"


def status_line(command: str = PREVIOUS, **extra) -> dict:
    return {"statusLine": {"type": "command", "command": command, **extra}}


def parsed(command: str):
    return parse_command(command, claude._is_complete_command)


def snapshot(sandbox) -> tuple[bytes | None, bytes | None]:
    return tuple(
        path.read_bytes() if path.exists() else None
        for path in (sandbox.settings_path, sandbox.registry)
    )


def assert_refused(sandbox, action: str = "install") -> str:
    before = snapshot(sandbox)
    code, errors = sandbox.run(action)
    assert code == 1
    assert errors.startswith("metreo: ")
    assert snapshot(sandbox) == before
    return errors


# CA1


def test_install_creates_settings_with_only_status_line(sandbox) -> None:
    sandbox.install()
    settings = sandbox.settings()
    assert list(settings) == ["statusLine"]
    assert settings["statusLine"]["type"] == "command"
    assert parsed(sandbox.command()).previous is None
    assert json.loads(sandbox.registry.read_text()) == {
        "version": 1,
        "config_dir": str(sandbox.config),
    }


def test_install_adds_status_line_to_existing_settings(sandbox) -> None:
    sandbox.write_settings({"model": "x"})
    sandbox.install()
    assert sandbox.settings()["model"] == "x"
    assert parsed(sandbox.command()).previous is None


def test_install_changes_only_the_command(sandbox) -> None:
    sandbox.write_settings({"model": "x", **status_line(padding=0, refreshInterval=5)})
    sandbox.install()
    settings = sandbox.settings()
    assert settings["statusLine"]["padding"] == 0
    assert settings["statusLine"]["refreshInterval"] == 5
    assert settings["model"] == "x"
    installed = parsed(sandbox.command())
    assert installed.previous == PREVIOUS
    assert installed.python == sys.executable
    assert installed.config_dir == str(sandbox.config)
    assert installed.state_dir == str(sandbox.state)


def test_installed_command_matches_the_specified_format(sandbox) -> None:
    metreo = "'/py' -I -m metreo claude statusline --config-dir '/c' --state-dir '/s'"
    assert render_command("/py", "/c", "/s", "anterior") == (
        "{ { /usr/bin/tee -p /dev/fd/3 || cat; } 3>&1 >&4 4>&- | /usr/bin/timeout -s KILL 1 "
        f"{metreo} >/dev/null 2>&1 4>&-; }} 4>&1 2>/dev/null | (\n:\nanterior\n)"
    )
    assert render_command("/py", "/c", "/s", None) == (
        f"{{ /usr/bin/timeout -s KILL 1 {metreo} >/dev/null 2>&1; }} 2>/dev/null || :"
    )


def test_install_refuses_missing_config_dir(sandbox) -> None:
    shutil.rmtree(sandbox.config)
    assert_refused(sandbox)
    assert not sandbox.config.exists()
    assert not sandbox.state.exists()


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '"x"',
        '{"statusLine": null}',
        '{"statusLine": "cmd"}',
        '{"statusLine": {"type": "other", "command": "x"}}',
        '{"statusLine": {"type": "command"}}',
        '{"statusLine": {"type": "command", "command": ""}}',
        '{"statusLine": {"type": "command", "command": 1}}',
    ],
)
def test_install_refuses_unusable_settings(sandbox, content) -> None:
    sandbox.settings_path.write_text(content)
    assert_refused(sandbox)


@pytest.mark.parametrize(
    "previous",
    [
        "   ",
        "if true; then",
        "echo 'aberto",
        "cat <<EOF\nx\nEOF",
        "echo a \\",
        "echo a \\\\\\",
        "echo \0",
        "cat <(echo x)",
        "echo \ud800",
    ],
)
def test_install_refuses_command_it_cannot_wrap(sandbox, previous) -> None:
    sandbox.write_settings(status_line(previous))
    assert_refused(sandbox)


def test_install_accepts_even_number_of_trailing_backslashes(sandbox) -> None:
    sandbox.write_settings(status_line("echo a \\\\"))
    sandbox.install()


@pytest.mark.parametrize("variable", ["CLAUDE_CONFIG_DIR", "XDG_STATE_HOME"])
def test_install_refuses_control_characters_in_paths(sandbox, monkeypatch, variable) -> None:
    path = sandbox.root / "a\nb"
    path.mkdir()
    monkeypatch.setenv(variable, str(path))
    assert sandbox.run("install")[0] == 1
    assert list(path.iterdir()) == []


def test_install_refuses_unencodable_python_path(sandbox, monkeypatch) -> None:
    monkeypatch.setattr(sys, "executable", "/tmp/\udcff/python")
    assert_refused(sandbox)


@pytest.mark.parametrize("failing", ["metreo", "tee", "timeout"])
def test_install_refuses_when_a_probe_fails(sandbox, monkeypatch, failing) -> None:
    real_run = subprocess.run

    def run(arguments, **kwargs):
        if any(Path(a).name == failing for a in arguments[:4]):
            return subprocess.CompletedProcess(arguments, 1)
        return real_run(arguments, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    sandbox.write_settings(status_line())
    assert_refused(sandbox)


def test_install_refuses_when_file_changes_before_the_swap(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    original = claude.claude_settings.plan_install

    def change_then_plan(*args):
        sandbox.write_settings(status_line("echo outro"))
        return original(*args)

    monkeypatch.setattr(claude.claude_settings, "plan_install", change_then_plan)
    assert sandbox.run("install")[0] == 1
    assert sandbox.command() == "echo outro"
    assert not sandbox.registry.exists()
    assert list(sandbox.config.glob(".metreo-tmp-*")) == []


def test_install_twice_changes_nothing_and_does_not_nest(sandbox) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    first = sandbox.settings_path.read_bytes()
    sandbox.registry.unlink()
    sandbox.install()
    assert sandbox.settings_path.read_bytes() == first
    assert sandbox.registry.exists()
    assert sandbox.command().count("metreo claude statusline") == 1


def test_reinstall_rewrites_new_paths_and_keeps_previous(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    sandbox.capture.write_text("{}")
    sandbox.snapshot.write_text("{}")
    old = sandbox.state
    monkeypatch.setenv("XDG_STATE_HOME", str(sandbox.root / "outro"))
    sandbox.xdg = sandbox.root / "outro"
    sandbox.install()
    installed = parsed(sandbox.command())
    assert installed.state_dir == str(sandbox.state)
    assert installed.previous == PREVIOUS
    assert sandbox.registry.exists()
    assert not (old / "claude_code" / "install.json").exists()
    assert not (old / "claude_code" / "capture.json").exists()
    assert not (old / "claude_code" / "snapshot.json").exists()


def test_reinstall_after_state_move_preserves_data(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    sandbox.capture.write_text('{"saved": true}')
    sandbox.snapshot.write_text('{"saved": true}')
    registry = sandbox.registry.read_bytes()
    old = sandbox.state
    new_xdg = sandbox.root / "novo"
    new_xdg.mkdir()
    shutil.move(old, new_xdg / "metreo")
    old.symlink_to(new_xdg / "metreo", target_is_directory=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(new_xdg))
    monkeypatch.setattr(claude, "LOCK_SECONDS", 0.1)
    sandbox.xdg = new_xdg

    sandbox.install()

    assert parsed(sandbox.command()).state_dir == str(sandbox.state)
    assert parsed(sandbox.command()).previous == PREVIOUS
    assert sandbox.registry.read_bytes() == registry
    assert sandbox.capture.read_text() == '{"saved": true}'
    assert sandbox.snapshot.read_text() == '{"saved": true}'


def test_install_refuses_strange_command(sandbox) -> None:
    sandbox.write_settings(status_line("x; metreo claude statusline"))
    assert_refused(sandbox)


def test_install_warns_when_hooks_are_disabled(sandbox) -> None:
    sandbox.write_settings({"disableAllHooks": True})
    assert "disableAllHooks" in sandbox.install()
    assert "statusLine" in sandbox.settings()


@pytest.mark.parametrize("registry", ["{", '{"version": 2, "config_dir": "/x"}', "[]"])
def test_install_refuses_corrupt_or_unknown_registry(sandbox, registry) -> None:
    sandbox.registry.parent.mkdir(parents=True)
    sandbox.registry.write_text(registry)
    assert "apague" in assert_refused(sandbox)


# CA2


def test_round_trip_restores_content_and_command(sandbox) -> None:
    original = {"env": {"A": "é"}, **status_line("echo 'a b'  # fim\n", padding=1)}
    sandbox.write_settings(original)
    sandbox.install()
    sandbox.capture.write_text("{}")
    sandbox.uninstall()
    assert sandbox.output == UNINSTALLED
    assert sandbox.settings() == original
    assert not sandbox.registry.exists()
    assert not sandbox.capture.exists()


def test_uninstall_keeps_fields_changed_after_install(sandbox) -> None:
    sandbox.write_settings(status_line(refreshInterval=5))
    sandbox.install()
    settings = sandbox.settings()
    settings["statusLine"]["refreshInterval"] = 9
    sandbox.write_settings(settings)
    sandbox.uninstall()
    assert sandbox.settings()["statusLine"] == {
        "type": "command",
        "command": PREVIOUS,
        "refreshInterval": 9,
    }


def test_uninstall_without_previous_removes_the_whole_key(sandbox) -> None:
    sandbox.install()
    settings = sandbox.settings()
    settings["statusLine"]["padding"] = 2
    sandbox.write_settings(settings)
    sandbox.uninstall()
    assert sandbox.settings_path.read_text() == "{}\n"


NOTHING_TO_UNINSTALL = (
    "Não havia captura da statusline do Claude Code para desinstalar neste perfil.\n"
)
UNINSTALLED = "Captura da statusline do Claude Code desinstalada.\n"


@pytest.mark.parametrize("content", [None, {}, status_line("echo meu"), {"statusLine": 3}])
def test_uninstall_leaves_unrelated_settings_alone(sandbox, content) -> None:
    if content is not None:
        sandbox.write_settings(content)
    before = snapshot(sandbox)
    assert sandbox.uninstall() == ""
    assert sandbox.output == NOTHING_TO_UNINSTALL
    assert snapshot(sandbox) == before


def test_uninstall_without_config_dir_or_registry_says_nothing_was_there(sandbox) -> None:
    shutil.rmtree(sandbox.config)
    assert sandbox.uninstall() == ""
    assert sandbox.output == NOTHING_TO_UNINSTALL


def test_uninstall_with_another_profile_registry_says_nothing_was_there(sandbox) -> None:
    sandbox.install()
    registry = sandbox.registry.read_bytes()
    sandbox.switch_profile("outro-perfil")
    assert sandbox.uninstall() == ""
    assert sandbox.output == NOTHING_TO_UNINSTALL
    assert sandbox.registry.read_bytes() == registry


def test_uninstall_with_unreadable_registry_and_no_command(sandbox) -> None:
    sandbox.registry.parent.mkdir(parents=True)
    sandbox.registry.write_text("{")
    errors = sandbox.uninstall()
    assert "ilegível" in errors
    assert sandbox.output == NOTHING_TO_UNINSTALL + errors


@pytest.mark.parametrize("content", ["{", "[]"])
def test_uninstall_refuses_invalid_settings(sandbox, content) -> None:
    sandbox.settings_path.write_text(content)
    assert_refused(sandbox, "uninstall")


def test_uninstall_refuses_when_file_changes_before_the_swap(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    original = claude.claude_settings.plan_uninstall

    def change_then_plan(*args):
        result = original(*args)
        sandbox.write_settings(status_line("echo outro"))
        return result

    monkeypatch.setattr(claude.claude_settings, "plan_uninstall", change_then_plan)
    assert sandbox.run("uninstall")[0] == 1
    assert sandbox.command() == "echo outro"
    assert sandbox.registry.exists()


def test_second_uninstall_cleans_leftovers_and_warns(sandbox) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    sandbox.capture.write_text("{}")
    sandbox.snapshot.write_text("{}")
    sandbox.write_settings(status_line("echo trocado-por-fora"))
    errors = sandbox.uninstall()
    assert "encadeado" in errors
    assert sandbox.output == UNINSTALLED + errors
    assert not sandbox.registry.exists()
    assert not sandbox.capture.exists()
    assert not sandbox.snapshot.exists()
    assert sandbox.command() == "echo trocado-por-fora"


def test_uninstall_keeps_unreadable_registry(sandbox) -> None:
    sandbox.install()
    sandbox.registry.write_text("{")
    assert "ilegível" in sandbox.uninstall()
    assert sandbox.registry.read_text() == "{"


def test_uninstall_without_config_dir_cleans_own_state(sandbox) -> None:
    sandbox.install()
    shutil.rmtree(sandbox.config)
    sandbox.uninstall()
    assert not sandbox.registry.exists()


@pytest.mark.parametrize("sharing", ["copy", "link"])
def test_uninstall_in_copied_or_linked_profile_keeps_the_other(sandbox, sharing) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    original = sandbox.config
    original_settings = sandbox.settings_path
    registry = sandbox.registry.read_bytes()
    other = sandbox.switch_profile("outro-perfil")
    if sharing == "copy":
        shutil.copy(original_settings, sandbox.settings_path)
    else:
        sandbox.settings_path.symlink_to(original_settings)
    errors = sandbox.uninstall()
    assert "outro perfil" in errors
    assert str(original) not in errors
    assert str(sandbox.state) not in errors
    assert sandbox.registry.read_bytes() == registry
    assert sandbox.command() == PREVIOUS
    assert (other / "settings.json").is_symlink() == (sharing == "link")


def test_uninstall_with_unreachable_state_dir_still_works(sandbox) -> None:
    blocker = sandbox.root / "arquivo"
    blocker.write_text("")
    command = render_command("/py", str(sandbox.config), str(blocker / "metreo"), PREVIOUS)
    sandbox.write_settings(status_line(command))
    sandbox.uninstall()
    assert sandbox.command() == PREVIOUS


# CA3


@pytest.mark.parametrize(
    "previous",
    [
        "echo \"a b\" 'c'",
        "  echo   espaços  ",
        "echo um\necho dois\n",
        "echo x # comentário no fim",
        "# só comentário",
        "a() { :; }; a | cat",
    ],
)
def test_recognition_round_trip(sandbox, previous) -> None:
    sandbox.write_settings(status_line(previous))
    sandbox.install()
    assert parsed(sandbox.command()).previous == previous
    sandbox.uninstall()
    assert sandbox.command() == previous


def test_paths_with_quotes_and_spaces_are_recognized() -> None:
    command = render_command("/a b/py'thon", "/c'/d", "/s \\x", "echo")
    installed = parsed(command)
    assert (installed.python, installed.config_dir, installed.state_dir) == (
        "/a b/py'thon",
        "/c'/d",
        "/s \\x",
    )


def wrapped(previous: str) -> str:
    return render_command("/py", "/c", "/s", previous)


@pytest.mark.parametrize(
    "command",
    [
        wrapped("echo") + " 2>/dev/null",
        "algo | " + wrapped("echo"),
        wrapped("echo") + " | (cat)",
        wrapped("echo\n) | (cat"),
        wrapped(""),
        wrapped(render_command("/py", "/c", "/s", None)),
        wrapped("if true; then"),
        "sh -c " + json.dumps(render_command("/py", "/c", "/s", None)),
        render_command("/py", "/c", "/s", None) + "\n",
    ],
)
def test_strange_commands_are_refused_without_changes(sandbox, command) -> None:
    assert parsed(command) is None
    sandbox.write_settings(status_line(command))
    errors = assert_refused(sandbox, "uninstall")
    assert "continua legível" in errors


def test_install_refuses_syntax_error_in_a_later_line(sandbox) -> None:
    sandbox.write_settings(status_line("echo um\necho )"))
    assert_refused(sandbox)


def test_edited_previous_stays_recognized(sandbox) -> None:
    sandbox.write_settings(status_line())
    sandbox.install()
    sandbox.write_settings(status_line(sandbox.command().replace(PREVIOUS, "echo editado")))
    sandbox.uninstall()
    assert sandbox.command() == "echo editado"


# CA4


@pytest.mark.parametrize("value", ["", "relative", "trailing", "link"])
def test_config_dir_is_resolved(sandbox, monkeypatch, value) -> None:
    monkeypatch.chdir(sandbox.home)
    link = sandbox.root / "link"
    link.symlink_to(sandbox.config)
    values = {"": "", "relative": ".claude", "trailing": f"{sandbox.config}/", "link": str(link)}
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", values[value])
    sandbox.install()
    assert parsed(sandbox.command()).config_dir == str(sandbox.config)
    assert json.loads(sandbox.registry.read_text())["config_dir"] == str(sandbox.config)


@pytest.mark.parametrize("value", [None, "relativo"])
def test_state_dir_falls_back_to_home(sandbox, monkeypatch, value) -> None:
    if value is None:
        monkeypatch.delenv("XDG_STATE_HOME")
    else:
        monkeypatch.setenv("XDG_STATE_HOME", value)
    sandbox.install()
    expected = sandbox.home / ".local" / "state" / "metreo"
    assert parsed(sandbox.command()).state_dir == str(expected)
    assert (expected / "claude_code" / "install.json").exists()


@pytest.mark.parametrize("other_command", [True, False, "strange", "invalid-json"])
def test_second_profile_needs_the_first_released(sandbox, other_command) -> None:
    sandbox.install()
    first_settings = sandbox.settings_path
    sandbox.capture.write_text("{}")
    sandbox.snapshot.write_text("{}")
    if other_command is False:
        first_settings.write_text("{}")
    elif other_command == "strange":
        first_settings.write_text(json.dumps(status_line("x metreo claude statusline")))
    elif other_command == "invalid-json":
        first_settings.write_text("{")
    second = sandbox.switch_profile("segundo")
    if other_command is False:
        sandbox.install()
        assert json.loads(sandbox.registry.read_text())["config_dir"] == str(second)
        assert not sandbox.capture.exists()
        assert not sandbox.snapshot.exists()
    else:
        assert_refused(sandbox)
        assert sandbox.capture.exists()
        assert sandbox.snapshot.exists()


def test_profile_without_settings_file_is_released(sandbox) -> None:
    sandbox.install()
    sandbox.settings_path.unlink()
    sandbox.switch_profile("segundo")
    sandbox.install()


def test_uninstall_only_removes_own_registry(sandbox) -> None:
    sandbox.install()
    sandbox.snapshot.write_text("{}")
    registry = sandbox.registry.read_bytes()
    sandbox.switch_profile("segundo")
    assert sandbox.uninstall() == ""
    assert sandbox.registry.read_bytes() == registry
    assert sandbox.snapshot.exists()


def test_copied_profile_in_the_same_state_is_refused(sandbox) -> None:
    sandbox.install()
    source = sandbox.settings_path
    sandbox.switch_profile("copia")
    shutil.copy(source, sandbox.settings_path)
    assert_refused(sandbox)


def test_copied_profile_with_another_state_keeps_the_original(sandbox, monkeypatch) -> None:
    sandbox.install()
    source, registry = sandbox.settings_path, sandbox.registry
    content = registry.read_bytes()
    copy = sandbox.switch_profile("copia")
    shutil.copy(source, sandbox.settings_path)
    sandbox.xdg = sandbox.root / "outro"
    monkeypatch.setenv("XDG_STATE_HOME", str(sandbox.xdg))
    sandbox.install()
    assert registry.read_bytes() == content
    assert parsed(sandbox.command()).config_dir == str(copy)


def test_released_registry_is_replaced_even_with_command_present(sandbox) -> None:
    sandbox.install()
    sandbox.registry.write_text(
        json.dumps({"version": 1, "config_dir": str(sandbox.root / "sumiu")})
    )
    before = sandbox.settings_path.read_bytes()
    sandbox.install()
    assert sandbox.settings_path.read_bytes() == before
    assert json.loads(sandbox.registry.read_text())["config_dir"] == str(sandbox.config)


def capture_now(sandbox, data: bytes) -> None:
    claude._capture(data, str(sandbox.config), sandbox.state, datetime.now(UTC))


def test_statusline_only_writes_for_the_registered_profile(sandbox) -> None:
    sandbox.install()
    sandbox.registry.write_text(
        json.dumps({"version": 1, "config_dir": str(sandbox.root / "outro")})
    )
    capture_now(sandbox, b"nada")
    assert not sandbox.capture.exists()


def test_capture_from_another_profile_is_treated_as_empty(sandbox) -> None:
    sandbox.install()
    moment = datetime.now(UTC)
    other = claude_code.CaptureState(
        str(sandbox.root / "outro"),
        {"five_hour": claude_code.WindowState(40.0, None, moment)},
        sessions=(claude_code.SessionState("resumo", moment, 1),),
    )
    sandbox.capture.write_bytes(claude_code.dump_state(other))
    capture_now(sandbox, b"nada")
    stored = claude_code.parse_state(sandbox.capture.read_bytes())
    assert stored.config_dir == str(sandbox.config)
    assert (stored.windows, stored.sessions) == ({}, ())


# CA5


def test_permissions_formatting_and_new_file_mode(sandbox) -> None:
    sandbox.write_settings({"nome": "ação"})
    sandbox.settings_path.chmod(0o640)
    sandbox.install()
    assert stat.S_IMODE(sandbox.settings_path.stat().st_mode) == 0o640
    text = sandbox.settings_path.read_text(encoding="utf-8")
    assert '\n  "nome": "ação",\n' in text
    assert text.endswith("}\n")

    sandbox.uninstall()
    sandbox.settings_path.unlink()
    previous = os.umask(0)
    try:
        sandbox.install()
    finally:
        os.umask(previous)
    assert stat.S_IMODE(sandbox.settings_path.stat().st_mode) == 0o600


def test_symlink_is_preserved_and_temporary_lives_next_to_target(sandbox, monkeypatch) -> None:
    dotfiles = sandbox.root / "dotfiles"
    dotfiles.mkdir()
    target = dotfiles / "claude.json"
    target.write_text("{}")
    sandbox.settings_path.symlink_to(target)
    (dotfiles / ".metreo-tmp-sobra").write_text("env")
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(descriptor):
        events.append(("fsync", Path(os.readlink(f"/proc/self/fd/{descriptor}"))))
        real_fsync(descriptor)

    def replace(source, destination):
        events.append(("replace", Path(source), Path(destination)))
        real_replace(source, destination)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    sandbox.install()
    assert sandbox.settings_path.is_symlink()
    assert "statusLine" in json.loads(target.read_text())
    swap = next(e for e in events if e[0] == "replace" and e[2] == target)
    assert swap[1].parent == dotfiles
    assert swap[1].name.startswith(".metreo-tmp-")
    assert events.index(("fsync", swap[1])) < events.index(swap)
    assert list(dotfiles.glob(".metreo-tmp-*")) == []


def test_failure_before_the_swap_leaves_the_original(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    before = sandbox.settings_path.read_bytes()

    def fail(descriptor):
        raise OSError("disco cheio")

    monkeypatch.setattr(os, "fsync", fail)
    assert sandbox.run("install")[0] == 1
    assert sandbox.settings_path.read_bytes() == before
    assert list(sandbox.config.glob(".metreo-tmp-*")) == []


@contextmanager
def holding(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDONLY if path.is_dir() else os.O_RDWR | os.O_CREAT
    descriptor = os.open(path, flags, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    try:
        yield
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("action", ["install", "uninstall"])
@pytest.mark.parametrize("lock", ["config", "install.lock", "capture.lock"])
def test_busy_lock_refuses_without_writing(sandbox, monkeypatch, action, lock) -> None:
    assert claude.LOCK_SECONDS == 5.0
    monkeypatch.setattr(claude, "LOCK_SECONDS", 0.1)
    sandbox.write_settings(status_line())
    if action == "uninstall":
        sandbox.install()
    path = sandbox.config if lock == "config" else sandbox.state / "claude_code" / lock
    with holding(path):
        errors = assert_refused(sandbox, action)
    assert errors == "metreo: outra operação do METREO está em andamento\n"


# Erros de sistema


NO_PERMISSION = (
    "metreo: sem permissão para acessar a configuração do Claude Code ou o estado do METREO; "
    "confira as permissões e tente de novo\n"
)
MISSING_FILE = (
    "metreo: um arquivo ou diretório necessário não existe; "
    "confira se o settings.json é um link simbólico quebrado\n"
)
IS_DIRECTORY = (
    "metreo: há um diretório no lugar do settings.json ou de um arquivo de estado do METREO; "
    "corrija-o e tente de novo\n"
)
FILESYSTEM = (
    "metreo: erro do sistema de arquivos; confira o espaço em disco e o acesso à configuração "
    "do Claude Code e ao estado do METREO\n"
)
INTERNAL = "metreo: erro interno do METREO\n"


@pytest.mark.parametrize("action", ["install", "uninstall"])
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PermissionError(13, SECRET, SECRET), NO_PERMISSION),
        (FileNotFoundError(2, SECRET, SECRET), MISSING_FILE),
        (IsADirectoryError(21, SECRET, SECRET), IS_DIRECTORY),
        (OSError(28, SECRET, SECRET), FILESYSTEM),
        (RuntimeError(SECRET), INTERNAL),
    ],
    ids=["permissao", "ausente", "diretorio", "os", "interno"],
)
def test_each_system_error_has_a_fixed_message(
    sandbox, monkeypatch, action, error, message
) -> None:
    def fail():
        raise error

    monkeypatch.setattr(claude, f"_{action}", fail)
    assert sandbox.run(action) == (1, message)
    assert sandbox.output == message


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("inexistente/settings.json", MISSING_FILE),
        ("diretorio", IS_DIRECTORY),
        ("settings.json", FILESYSTEM),
    ],
    ids=["link-quebrado", "link-para-diretorio", "link-em-ciclo"],
)
def test_install_with_unusable_settings_link(sandbox, target, message) -> None:
    (sandbox.root / "diretorio").mkdir()
    base = sandbox.config if target == "settings.json" else sandbox.root
    sandbox.settings_path.symlink_to(base / target)
    assert sandbox.run("install") == (1, message)
    assert sandbox.output == message


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora a permissão de escrita")
def test_install_without_write_permission_in_the_config_dir(sandbox) -> None:
    sandbox.config.chmod(0o500)
    try:
        assert sandbox.run("install") == (1, NO_PERMISSION)
    finally:
        sandbox.config.chmod(0o700)
    assert sandbox.output == NO_PERMISSION


def test_installs_with_different_state_dirs_exclude_each_other(sandbox, monkeypatch) -> None:
    sandbox.write_settings(status_line())
    inside, release = threading.Event(), threading.Event()
    original = claude.claude_settings.plan_install

    def slow_plan(*args):
        inside.set()
        release.wait(5)
        return original(*args)

    monkeypatch.setattr(claude.claude_settings, "plan_install", slow_plan)
    codes = []
    first = threading.Thread(target=lambda: codes.append(claude.install()))
    first.start()
    assert inside.wait(5)
    try:
        monkeypatch.setattr(claude, "LOCK_SECONDS", 0.1)
        monkeypatch.setattr(claude.claude_settings, "plan_install", original)
        monkeypatch.setenv("XDG_STATE_HOME", str(sandbox.root / "outro"))
        assert claude.install() == 1
    finally:
        release.set()
        first.join()
    assert codes == [0]


def test_lock_files_remain(sandbox) -> None:
    sandbox.install()
    sandbox.uninstall()
    assert (sandbox.state / "claude_code" / "install.lock").exists()
    assert (sandbox.state / "claude_code" / "capture.lock").exists()


# CA6


def test_secret_never_leaves_settings(sandbox, monkeypatch) -> None:
    arguments = []
    real_popen = subprocess.Popen

    class Recorder(real_popen):
        def __init__(self, args, *rest, **kwargs):
            arguments.append(args)
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Recorder)
    secret_settings = {"env": {"TOKEN": SECRET}, **status_line(f"echo {SECRET}")}
    outputs = []

    def run(action):
        sandbox.run(action)
        outputs.append(sandbox.output)

    sandbox.write_settings(secret_settings)
    run("install")
    run("install")
    run("uninstall")
    run("uninstall")
    # Recusas e erros.
    for content in (
        json.dumps(secret_settings)[:-1],
        json.dumps(status_line(f"echo '{SECRET}")),
        json.dumps(status_line(f"{SECRET}; metreo claude statusline")),
    ):
        sandbox.settings_path.write_text(content)
        run("install")
        run("uninstall")
    sandbox.write_settings(secret_settings)

    def fail(*args, **kwargs):
        raise OSError(SECRET)

    monkeypatch.setattr(claude.files, "write_atomic", fail)
    run("install")

    assert all(SECRET not in output for output in outputs)
    assert arguments, "os subprocessos precisam ter sido observados"
    assert all(SECRET not in str(argument) for argument in arguments)
    for path in sandbox.xdg.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes()


def test_installed_metreo_arguments_do_not_carry_the_previous_command(sandbox) -> None:
    sandbox.write_settings(status_line(f"echo {SECRET}"))
    sandbox.install()
    record = sandbox.root / "args"
    fake = sandbox.root / "python"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {record}\ncat >/dev/null\n')
    fake.chmod(0o755)
    command = sandbox.command().replace(f"'{sys.executable}'", f"'{fake}'")
    subprocess.run(["/bin/sh", "-c", command], input=b"{}", capture_output=True, check=True)
    assert "statusline" in record.read_text()
    assert SECRET not in record.read_text()


@pytest.mark.parametrize("mode", [0o400, 0o640, 0o644])
def test_temporary_stays_private_until_the_swap(sandbox, monkeypatch, mode) -> None:
    sandbox.write_settings({"env": {"TOKEN": "x"}})
    sandbox.settings_path.chmod(mode)
    seen = []
    real_fsync = os.fsync
    real_check = claude._SettingsFile.check_unchanged

    def temporary_modes() -> list[int]:
        return [stat.S_IMODE(p.stat().st_mode) for p in sandbox.config.glob(".metreo-tmp-*")]

    def fsync(descriptor: int) -> None:
        seen.append(temporary_modes())
        real_fsync(descriptor)

    def check_unchanged(self) -> None:
        seen.append(temporary_modes())
        real_check(self)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(claude._SettingsFile, "check_unchanged", check_unchanged)

    assert claude.install() == 0

    # Os dois primeiros registros com temporário no perfil: dados gravados e conferência.
    assert [modes for modes in seen if modes][:2] == [[0o600], [0o600]]
    assert stat.S_IMODE(sandbox.settings_path.stat().st_mode) == mode
