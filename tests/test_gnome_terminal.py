"""Comando do terminal e abertura do processo (issue #67)."""

import subprocess
import threading

import pytest

from metreo.interfaces.gnome import terminal

TUI = ["/venv/python", "-I", "-m", "metreo", "tui"]
STATUS = ["sh", "-c", '"$@"; read -r _', "sh", "/venv/python", "-I", "-m", "metreo", "status"]


def only(*names):
    return lambda name: f"/usr/bin/{name}" if name in names else None


@pytest.mark.parametrize(
    ("available", "prefix"),
    [
        (("xdg-terminal-exec", "gnome-terminal"), ["xdg-terminal-exec"]),
        (("gnome-terminal",), ["gnome-terminal", "--"]),
    ],
)
def test_argument_lists_for_each_terminal(available, prefix) -> None:
    """CA15."""
    which = only(*available)
    assert terminal.command("tui", "/venv/python", which) == prefix + TUI
    assert terminal.command("status", "/venv/python", which) == prefix + STATUS


class Process:
    def __init__(self, code=0) -> None:
        self.code = code
        self.waited = threading.Event()

    def wait(self):
        self.waited.set()
        return self.code


def open_with(popen, which=None, failed=None) -> bool:
    return terminal.open_terminal(
        "tui",
        failed.set if failed else lambda: None,
        python="/venv/python",
        which=which or only("gnome-terminal"),
        popen=popen,
    )


def test_opens_in_its_own_session_and_reaps_the_process() -> None:
    """CA15."""
    process = Process()
    calls = []

    def popen(arguments, **options):
        calls.append((arguments, options))
        return process

    assert open_with(popen)
    arguments, options = calls[0]
    assert arguments == ["gnome-terminal", "--", *TUI]
    assert options["start_new_session"] and options["stdin"] is subprocess.DEVNULL
    assert "shell" not in options
    assert process.waited.wait(5)


def test_no_terminal_or_failed_start_is_reported() -> None:
    """CA16."""

    def broken(arguments, **options):
        raise OSError

    assert not open_with(broken)
    assert not open_with(broken, which=only())

    failed = threading.Event()
    assert open_with(lambda arguments, **options: Process(1), failed=failed)
    assert failed.wait(5)
