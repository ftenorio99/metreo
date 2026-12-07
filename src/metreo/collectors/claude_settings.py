"""Formato do comando de `statusLine` e transformação do `settings.json` (SPEC-5).

Funções puras. As mensagens de recusa nunca reproduzem o comando anterior nem outro
valor do `settings.json`: qualquer um deles pode conter um segredo.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

MARKER = "metreo claude statusline"

# O `tee` entrega a entrada ao comando anterior e manda uma cópia ao METREO, que fica fora
# do caminho dela. Sem o `tee`, o `cat` entrega a entrada.
_PIPE_HEAD = "{ { /usr/bin/tee -p /dev/fd/3 || cat; } 3>&1 >&4 4>&- | /usr/bin/timeout -s KILL 1 "
_PIPE_TAIL = " >/dev/null 2>&1 4>&-; } 4>&1 2>/dev/null | (\n:\n"
_CLOSING = "\n)"
_ALONE_HEAD = "{ /usr/bin/timeout -s KILL 1 "
_ALONE_TAIL = " >/dev/null 2>&1; } 2>/dev/null || :"

_QUOTED = r"'((?:[^']|'\\'')*)'"
_METREO = rf"{_QUOTED} -I -m {MARKER} --config-dir {_QUOTED} --state-dir {_QUOTED}"
_PIPE = re.compile(re.escape(_PIPE_HEAD) + _METREO + re.escape(_PIPE_TAIL))
_ALONE = re.compile(re.escape(_ALONE_HEAD) + _METREO + re.escape(_ALONE_TAIL))

type CompleteCommand = Callable[[str], bool]


class Refusal(Exception):
    """Motivo, sem valores do arquivo, para não instalar nem desinstalar."""


@dataclass(frozen=True)
class InstalledCommand:
    python: str
    config_dir: str
    state_dir: str
    previous: str | None


def render_command(python: str, config_dir: str, state_dir: str, previous: str | None) -> str:
    metreo = (
        f"{_quote(python)} -I -m {MARKER} "
        f"--config-dir {_quote(config_dir)} --state-dir {_quote(state_dir)}"
    )
    if previous is None:
        return f"{_ALONE_HEAD}{metreo}{_ALONE_TAIL}"
    return f"{_PIPE_HEAD}{metreo}{_PIPE_TAIL}{previous}{_CLOSING}"


def _quote(path: str) -> str:
    escaped = path.replace("'", "'\\''")
    return f"'{escaped}'"


def parse_command(command: str, is_complete_command: CompleteCommand) -> InstalledCommand | None:
    """Reconhece só o que um dos dois formatos reproduz byte a byte."""
    previous = None
    match = _ALONE.fullmatch(command)
    if match is None:
        match = _PIPE.match(command)
        if match is None or not command.endswith(_CLOSING):
            return None
        previous = command[match.end() : -len(_CLOSING)]
    python, config_dir, state_dir = (group.replace("'\\''", "'") for group in match.groups())
    if render_command(python, config_dir, state_dir, previous) != command:
        return None
    if previous is not None and not is_valid_previous(previous, is_complete_command):
        return None
    return InstalledCommand(python, config_dir, state_dir, previous)


def is_valid_previous(command: str, is_complete_command: CompleteCommand) -> bool:
    if not command.strip() or MARKER in command or "\0" in command:
        return False
    try:
        command.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return is_complete_command(command)


def load_settings(data: bytes) -> dict:
    try:
        settings = json.loads(data.decode("utf-8"))
    except ValueError, RecursionError:
        raise Refusal("settings.json não é um JSON válido") from None
    if not isinstance(settings, dict):
        raise Refusal("a raiz do settings.json não é um objeto")
    return settings


def dump_settings(settings: dict) -> bytes:
    try:
        return (json.dumps(settings, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except ValueError, RecursionError:
        raise Refusal("o settings.json não pode ser regravado sem alterar os dados") from None


def current_command(settings: dict | None) -> str | None:
    """Texto de `statusLine.command`, se houver, seja qual for o resto do campo."""
    status_line = (settings or {}).get("statusLine")
    if not isinstance(status_line, dict):
        return None
    command = status_line.get("command")
    return command if isinstance(command, str) else None


def installed_command(
    settings: dict | None, is_complete_command: CompleteCommand
) -> InstalledCommand | None:
    """Comando do METREO instalado; `None` sem relação com ele; recusa se for estranho."""
    command = current_command(settings)
    if command is None or MARKER not in command:
        return None
    installed = parse_command(command, is_complete_command)
    if installed is None:
        raise Refusal(
            "o comando da statusline cita o METREO mas não está no formato instalado; "
            "o comando anterior continua legível no próprio settings.json"
        )
    return installed


def plan_install(
    settings: dict | None,
    python: str,
    config_dir: str,
    state_dir: str,
    is_complete_command: CompleteCommand,
) -> dict | None:
    """Novo conteúdo do `settings.json`, ou `None` quando não há o que mudar."""
    if settings is None or "statusLine" not in settings:
        command = render_command(python, config_dir, state_dir, None)
        return {**(settings or {}), "statusLine": {"type": "command", "command": command}}

    status_line = settings["statusLine"]
    if (
        not isinstance(status_line, dict)
        or status_line.get("type") != "command"
        or not current_command(settings)
    ):
        raise Refusal("o campo statusLine não é um comando")

    installed = installed_command(settings, is_complete_command)
    if installed is not None:
        previous = installed.previous
    else:
        previous = status_line["command"]
        trailing_backslashes = len(previous) - len(previous.rstrip("\\"))
        if (
            "<<" in previous
            or trailing_backslashes % 2
            or not is_valid_previous(previous, is_complete_command)
        ):
            raise Refusal(
                "não dá para envolver o comando atual da statusline sem mudar o sentido dele"
            )

    command = render_command(python, config_dir, state_dir, previous)
    if command == status_line["command"]:
        return None
    return {**settings, "statusLine": {**status_line, "command": command}}


def plan_uninstall(settings: dict | None, is_complete_command: CompleteCommand) -> dict | None:
    """Novo conteúdo do `settings.json`, ou `None` quando não há o que mudar."""
    installed = installed_command(settings, is_complete_command)
    if installed is None:
        return None
    if installed.previous is None:
        return {key: value for key, value in settings.items() if key != "statusLine"}
    return {**settings, "statusLine": {**settings["statusLine"], "command": installed.previous}}
