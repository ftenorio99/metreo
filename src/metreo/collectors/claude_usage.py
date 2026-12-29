"""Consulta de uso do Claude Code pelo protocolo de controle de `claude -p` (ADR 0011).

Só vão `initialize` e `get_usage`: nenhuma mensagem de usuário chega a um modelo, e um pedido
vindo do processo é recusado. Nada da resposta é guardado além do percentual usado e da hora
de renovação das duas janelas; nenhum texto dela vira mensagem.
"""

import json
import math
import os
import selectors
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metreo.core.drift import Field, Obj, Scalar, check_shape
from metreo.core.snapshot import FailureReason

from .line_process import (
    Cancellation,
    LineSession,
    discard_process,
    drain,
    encode_message,
    end_group,
    wait_exit,
)

CLAUDE_ARGS = (
    "-p",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
    "--safe-mode",
    "--setting-sources",
    "",
    "--strict-mcp-config",
    "--tools",
    "",
    "--no-session-persistence",
)
TIMEOUT = 30.0
# Espera pela saída normal depois de fechar o stdin, para não interromper uma renovação de
# credencial do próprio Claude Code; num sinal ao METREO, cai para `SIGNAL_GRACE`.
EXIT_GRACE = 5.0
SIGNAL_GRACE = 2.0
TERM_GRACE = 2.0
MAX_LINE = 1_048_576
MAX_TOTAL = 4_194_304
MAX_REPLIES = 1_048_576
WINDOW_NAMES = ("five_hour", "seven_day")
_TOLERANCE = 0.001
_UNSUPPORTED = "metreo: método não suportado"

_ENV_NAMES = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TMPDIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
    *(
        name
        for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY")
        for name in (proxy, proxy.lower())
    ),
)

_WINDOW = Obj(
    {
        "utilization": Field(Scalar("number", nullable=True), required=False),
        "resets_at": Field(Scalar("string", nullable=True), required=False),
    },
    nullable=True,
)
_SHAPE = Obj(
    {
        "rate_limits_available": Field(Scalar("boolean")),
        "rate_limits": Field(
            Obj({name: Field(_WINDOW, required=False) for name in WINDOW_NAMES}, nullable=True)
        ),
    }
)


class ClaudeAbsent(Exception):
    """O executável não existe no momento de executar."""


class ClaudeFailure(Exception):
    """Falha da consulta, só com o motivo fixo."""

    def __init__(self, reason: FailureReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class ClaudeInterrupted(Exception):
    """Um sinal registrado interrompeu a consulta; o grupo já foi encerrado."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


@dataclass(frozen=True)
class WindowUsage:
    used_percentage: float
    resets_at: float | None


@dataclass(frozen=True)
class UsageRead:
    """As janelas que a resposta trouxe, por nome, e o horário dela."""

    windows: Mapping[str, WindowUsage]
    received_at: datetime


def find_claude(environ: Mapping[str, str]) -> str | None:
    """`claude` no `PATH`, em `~/.local/bin` e em `~/.claude/local`, nessa ordem."""
    found = shutil.which("claude", path=environ.get("PATH", os.defpath))
    if found is not None:
        return os.path.abspath(found)
    home = Path(environ.get("HOME") or os.path.expanduser("~"))
    for candidate in (home / ".local/bin/claude", home / ".claude/local/claude"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def child_env(environ: Mapping[str, str], profile: str) -> dict[str, str]:
    """Só as variáveis da lista; `CLAUDE_CONFIG_DIR` segue o perfil (caminho resolvido)."""
    env = {name: environ[name] for name in _ENV_NAMES if name in environ}
    env["DISABLE_AUTOUPDATER"] = "1"
    current = environ.get("CLAUDE_CONFIG_DIR")
    home = environ.get("HOME") or os.path.expanduser("~")
    if current and os.path.realpath(current) == profile:
        env["CLAUDE_CONFIG_DIR"] = current
    elif profile != os.path.realpath(os.path.join(home, ".claude")):
        env["CLAUDE_CONFIG_DIR"] = profile
    return env


def parse_usage(response: object, received_at: datetime) -> UsageRead:
    """Valida só os campos usados da resposta de `get_usage`."""
    if not isinstance(response, dict):
        raise ClaudeFailure(FailureReason.SCHEMA_DRIFT)
    used = {
        key: response[key] for key in ("rate_limits_available", "rate_limits") if key in response
    }
    limits = used.get("rate_limits")
    if isinstance(limits, dict):
        used["rate_limits"] = {
            name: {k: v for k, v in window.items() if k in ("utilization", "resets_at")}
            if isinstance(window, dict)
            else window
            for name, window in limits.items()
            if name in WINDOW_NAMES
        }
    if any(finding.category.is_breaking for finding in check_shape(used, _SHAPE)):
        raise ClaudeFailure(FailureReason.SCHEMA_DRIFT)
    if not used["rate_limits_available"]:
        raise ClaudeFailure(FailureReason.AUTH_ERROR)
    limits = used["rate_limits"]
    if limits is None:
        raise ClaudeFailure(FailureReason.PROCESS_ERROR)

    windows = {}
    for name, window in limits.items():
        if window is None or window.get("utilization") is None:
            continue
        windows[name] = WindowUsage(
            _percentage(window["utilization"]), _epoch(window.get("resets_at"))
        )
    if not windows:
        raise ClaudeFailure(FailureReason.SCHEMA_DRIFT)
    return UsageRead(windows, received_at)


def _percentage(value: float) -> float:
    if not (math.isfinite(value) and -_TOLERANCE <= value <= 100 + _TOLERANCE):
        raise ClaudeFailure(FailureReason.INVALID_RESPONSE)
    return float(min(max(value, 0), 100))


def _epoch(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.utcoffset() is None:
            raise ValueError
        return moment.timestamp()
    except ValueError, OverflowError, OSError:
        raise ClaudeFailure(FailureReason.INVALID_RESPONSE) from None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def read_usage(
    executable: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = TIMEOUT,
    monotonic: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = _utcnow,
    cancel: Cancellation | None = None,
) -> UsageRead:
    """Executa `initialize` → `get_usage`.

    Levanta `ClaudeAbsent`, `ClaudeFailure` ou `ClaudeInterrupted`. O grupo do processo é
    sempre encerrado antes de retornar.
    """
    deadline = monotonic() + timeout
    try:
        process = subprocess.Popen(
            [executable, *CLAUDE_ARGS],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            env=dict(env),
            start_new_session=True,
            close_fds=True,
        )
    except FileNotFoundError:
        if os.path.exists(executable):
            raise ClaudeFailure(FailureReason.PROCESS_ERROR) from None
        raise ClaudeAbsent from None
    except OSError:
        raise ClaudeFailure(FailureReason.PROCESS_ERROR) from None
    session = None
    try:
        session = _Session(process, deadline, monotonic, now, cancel)
        return session.run()
    finally:
        if session is not None:
            session.close()
        else:
            discard_process(process)


def _request(request_id: str, **request: Any) -> dict[str, Any]:
    return {"type": "control_request", "request_id": request_id, "request": request}


class _Session(LineSession):
    max_line = MAX_LINE
    max_total = MAX_TOTAL
    max_replies = MAX_REPLIES
    expected = "metreo-initialize"

    def __init__(
        self,
        process: subprocess.Popen,
        deadline: float,
        monotonic: Callable[[], float],
        now: Callable[[], datetime],
        cancel: Cancellation | None,
    ) -> None:
        super().__init__(process, deadline, monotonic, cancel)
        self.now = now

    def _failure(self, reason: FailureReason) -> ClaudeFailure:
        return ClaudeFailure(reason)

    def _interrupted(self, signum: int) -> ClaudeInterrupted:
        return ClaudeInterrupted(signum)

    def _start(self) -> None:
        self._send(_request(self.expected, subtype="initialize"))

    def _handle(self, line: bytes) -> bool:
        if not line.strip():
            return False
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError, RecursionError:
            raise ClaudeFailure(FailureReason.INVALID_RESPONSE) from None
        if not isinstance(message, dict):
            raise ClaudeFailure(FailureReason.INVALID_RESPONSE)
        if message.get("type") == "control_request":
            self._refuse(message.get("request_id"))
            return False
        if message.get("type") != "control_response":
            return False
        response = message.get("response")
        if not isinstance(response, dict) or response.get("request_id") != self.expected:
            return False
        if response.get("subtype") != "success":
            raise ClaudeFailure(FailureReason.PROCESS_ERROR)
        if self.expected == "metreo-initialize":
            self.expected = "metreo-usage"
            self._send(_request(self.expected, subtype="get_usage", skip_behaviors=True))
            return False
        self.received = parse_usage(response.get("response"), self.now())
        return True

    def _refuse(self, request_id: object) -> None:
        if not isinstance(request_id, str):
            return
        error = {"subtype": "error", "request_id": request_id, "error": _UNSUPPORTED}
        self._queue_reply(encode_message({"type": "control_response", "response": error}))

    def close(self) -> None:
        """Fecha o stdin, espera a saída normal e só então encerra o grupo."""
        self.selector.close()
        self._flush_replies()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self._wait_normal_exit()
        end_group(self.process, self.pidfd, TERM_GRACE)

    def _flush_replies(self) -> None:
        """Uma recusa ainda na fila sai se couber no pipe, sem esperar."""
        if self.pending:
            try:
                os.write(self.stdin, self.pending)
            except OSError:
                pass

    def _wait_normal_exit(self) -> None:
        """Espera até `EXIT_GRACE`, lendo e descartando a saída para ele não travar nela."""
        deadline = self.monotonic() + EXIT_GRACE
        with selectors.DefaultSelector() as selector:
            os.set_blocking(self.stdout, False)
            selector.register(self.pidfd, selectors.EVENT_READ, "exit")
            selector.register(self.stdout, selectors.EVENT_READ, "out")
            if self.cancel is not None:
                selector.register(self.cancel.fileno(), selectors.EVENT_READ, "cancel")
            signalled = False
            while True:
                if not signalled and self.cancel is not None and self.cancel.requested():
                    signalled = True
                    deadline = min(deadline, self.monotonic() + SIGNAL_GRACE)
                remaining = deadline - self.monotonic()
                if remaining <= 0 or wait_exit(self.pidfd, self.process.pid, 0) is not None:
                    return
                for key, _ in selector.select(remaining):
                    if key.data == "exit":
                        return
                    if key.data == "cancel":
                        drain(key.fd)
                    elif not os.read(self.stdout, 65_536):
                        selector.unregister(self.stdout)
