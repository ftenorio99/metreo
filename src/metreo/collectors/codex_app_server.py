"""Consulta ao `codex app-server --stdio` por JSON-RPC, num processo de grupo próprio (SPEC-6).

Nenhum texto da fonte (stderr, `error.message`, `error.data`, exceções) é guardado ou
repassado: as falhas levam só um motivo fixo do METREO.
"""

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metreo import __version__
from metreo.core.snapshot import FailureReason

from .line_process import (
    Cancellation,
    LineSession,
    discard_process,
    encode_message,
    end_group,
    wait_exit,
)

CODEX_ARGS = (
    "app-server",
    "--stdio",
    "-c",
    "analytics.enabled=false",
    "-c",
    'otel.exporter="none"',
    "-c",
    'otel.trace_exporter="none"',
    "-c",
    'otel.metrics_exporter="none"',
)
TIMEOUT = 45.0
TERM_GRACE = 2.0
MAX_LINE = 1_048_576
MAX_TOTAL = 4_194_304
MAX_REPLIES = 1_048_576
_INTERPRETER_MISSING = 127
_OPT_OUT = ["remoteControl/status/changed"]
_UNSUPPORTED = {"code": -32601, "message": "metreo: método não suportado"}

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
    "CODEX_HOME",
    "CODEX_SQLITE_HOME",
    "CODEX_CA_CERTIFICATE",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    *(
        name
        for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY")
        for name in (proxy, proxy.lower())
    ),
)
ALLOWED_ENV = frozenset(_ENV_NAMES)


class InvalidCodexPath(ValueError):
    """`--codex` inválido; `kind` é `not_executable` ou `colon_in_dir`."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class CodexAbsent(Exception):
    """O executável não existe no momento de executar."""


class CodexFailure(Exception):
    """Falha da consulta, só com o motivo fixo."""

    def __init__(self, reason: FailureReason, *, interpreter_missing: bool = False) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.interpreter_missing = interpreter_missing


class CodexInterrupted(Exception):
    """Um sinal registrado interrompeu a consulta; o grupo já foi encerrado."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


@dataclass(frozen=True)
class RateLimitsRead:
    result: dict[str, Any]
    received_at: datetime


def validate_explicit(path: str, cwd: str) -> str:
    """Caminho absoluto (sem resolver links) de um `--codex` executável."""
    absolute = path if os.path.isabs(path) else os.path.join(cwd, path)
    if not (os.path.isfile(absolute) and os.access(absolute, os.X_OK)):
        raise InvalidCodexPath("not_executable")
    if ":" in os.path.dirname(absolute):
        raise InvalidCodexPath("colon_in_dir")
    return absolute


def find_on_path(path_env: str | None) -> str | None:
    found = shutil.which("codex", path=path_env)
    return None if found is None else os.path.abspath(found)


def find_in_fnm(environ: Mapping[str, str]) -> str | None:
    """Reserva para quando o `PATH` não tem o `codex`: o Node do alias `default` do `fnm`.

    Não executa o `fnm` nem resolve links: o caminho pelo alias não depende do terminal.
    """
    base = environ.get("FNM_DIR") or _default_fnm_dir(environ)
    if base is None:
        return None
    directory = os.path.abspath(os.path.join(base, "aliases", "default", "bin"))
    # Um diretório com ':' não pode ir na frente do `PATH` do Codex.
    return None if ":" in directory else find_on_path(directory)


def _default_fnm_dir(environ: Mapping[str, str]) -> str | None:
    """A mesma escolha do `fnm` no Linux: o diretório de dados, se existir; senão `~/.fnm`."""
    home = environ.get("HOME")
    data_home = environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(data_home):
        if not home:
            return None
        data_home = os.path.join(home, ".local", "share")
    modern = os.path.join(data_home, "fnm")
    if os.path.isdir(modern) or not home:
        return modern
    return os.path.join(home, ".fnm")


def child_env(environ: Mapping[str, str], executable_dir: str | None) -> dict[str, str]:
    """Só as variáveis da lista; `executable_dir` vai na frente do `PATH`.

    É o diretório do `codex` indicado por `--codex` ou achado no `fnm`, onde está o `node`.
    """
    env = {name: environ[name] for name in _ENV_NAMES if name in environ}
    if executable_dir is not None:
        current = env.get("PATH")
        env["PATH"] = f"{executable_dir}{os.pathsep}{current}" if current else executable_dir
    return env


def unsupported_reply(request_id: int | str) -> bytes:
    return encode_message({"id": request_id, "error": _UNSUPPORTED})


def _utcnow() -> datetime:
    return datetime.now(UTC)


def read_rate_limits(
    executable: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = TIMEOUT,
    monotonic: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = _utcnow,
    cancel: Cancellation | None = None,
) -> RateLimitsRead:
    """Executa a sequência `initialize` → `initialized` → `account/rateLimits/read`.

    Levanta `CodexAbsent`, `CodexFailure` ou `CodexInterrupted`. O grupo do processo é
    sempre encerrado antes de retornar.
    """
    deadline = monotonic() + timeout
    try:
        process = subprocess.Popen(
            [executable, *CODEX_ARGS],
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
            # O executável existe: falta o interpretador do `#!`.
            raise CodexFailure(FailureReason.PROCESS_ERROR, interpreter_missing=True) from None
        raise CodexAbsent from None
    except OSError:
        raise CodexFailure(FailureReason.PROCESS_ERROR) from None
    session = None
    try:
        session = _Session(process, deadline, monotonic, now, cancel)
        return session.run()
    finally:
        if session is not None:
            session.close()
        else:
            discard_process(process)


class _Session(LineSession):
    max_line = MAX_LINE
    max_total = MAX_TOTAL
    max_replies = MAX_REPLIES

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
        self.expected = 0

    def _failure(self, reason: FailureReason) -> CodexFailure:
        return CodexFailure(reason)

    def _interrupted(self, signum: int) -> CodexInterrupted:
        return CodexInterrupted(signum)

    def _start(self) -> None:
        self._send(
            {
                "method": "initialize",
                "id": 0,
                "params": {
                    "clientInfo": {"name": "metreo", "title": "METREO", "version": __version__},
                    "capabilities": {"optOutNotificationMethods": _OPT_OUT},
                },
            }
        )

    def _handle(self, line: bytes) -> bool:
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError, RecursionError:
            return False
        if not isinstance(message, dict):
            return False
        if "method" in message:
            request_id = message.get("id")
            if type(request_id) in (int, str):
                self._reply(request_id)
            return False
        if type(message.get("id")) is not int or message["id"] != self.expected:
            return False
        if "error" in message:
            raise CodexFailure(FailureReason.PROCESS_ERROR)
        result = message.get("result")
        if not isinstance(result, dict):
            raise CodexFailure(FailureReason.INVALID_RESPONSE)
        if self.expected == 0:
            self.expected = 1
            self._send({"method": "initialized"})
            self._send(
                {
                    "method": "account/rateLimits/read",
                    "id": 1,
                    "params": {"excludeResetCreditDetails": True},
                }
            )
            return False
        self.received = RateLimitsRead(result, self.now())
        return True

    def _reply(self, request_id: int | str) -> None:
        self._queue_reply(unsupported_reply(request_id))

    # -- fim ---------------------------------------------------------------------------

    def _ended(self) -> CodexFailure:
        """O processo terminou, fechou o stdout ou o stdin quebrou antes da resposta."""
        status = wait_exit(self.pidfd, self.process.pid, min(TERM_GRACE, self._remaining()))
        missing = status is not None and status == _INTERPRETER_MISSING
        return CodexFailure(FailureReason.PROCESS_ERROR, interpreter_missing=missing)

    def _remaining(self) -> float:
        return max(0.0, self.deadline - self.monotonic())

    def close(self) -> None:
        """Fecha o stdin, `SIGTERM` ao grupo, espera sem recolher, `SIGKILL`, recolhe."""
        self.selector.close()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        end_group(self.process, self.pidfd, TERM_GRACE)
