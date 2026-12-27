"""Abre a TUI ou o `metreo status` num terminal novo (issue #67).

Sempre com lista de argumentos e sem nenhum dado lido do estado.
"""

import shutil
import subprocess
import threading
import time
from collections.abc import Callable

# Texto fixo: o comando vem em `"$@"`, e nenhum caminho é interpretado pelo shell.
KEEP_OPEN = '"$@"; read -r _'
# Um terminal que sai com erro antes disto não chegou a abrir.
_QUICK_SECONDS = 5.0


def command(
    target: str, python: str, which: Callable[[str], str | None] = shutil.which
) -> list[str] | None:
    """A lista de `target` (`tui` ou `status`), ou `None` sem terminal conhecido."""
    if target == "tui":
        inner = [python, "-I", "-m", "metreo", "tui"]
    else:
        inner = ["sh", "-c", KEEP_OPEN, "sh", python, "-I", "-m", "metreo", "status"]
    if which("xdg-terminal-exec"):
        return ["xdg-terminal-exec", *inner]
    if which("gnome-terminal"):
        return ["gnome-terminal", "--", *inner]
    return None


def open_terminal(
    target: str,
    on_failure: Callable[[], None],
    *,
    python: str,
    which: Callable[[str], str | None] = shutil.which,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    monotonic: Callable[[], float] = time.monotonic,
) -> bool:
    arguments = command(target, python, which)
    if arguments is None:
        return False
    try:
        # Sessão própria: o terminal continua aberto se o indicador sair.
        process = popen(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    started = monotonic()

    def reap() -> None:
        # O `wait` recolhe o processo terminado, que não vira zumbi.
        if process.wait() != 0 and monotonic() - started < _QUICK_SECONDS:
            on_failure()

    threading.Thread(target=reap, daemon=True).start()
    return True
