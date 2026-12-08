"""Consulta ao `codex app-server --stdio` por JSON-RPC, num processo de grupo próprio (SPEC-6).

Nenhum texto da fonte (stderr, `error.message`, `error.data`, exceções) é guardado ou
repassado: as falhas levam só um motivo fixo do METREO.
"""

import json
import os
import selectors
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from metreo import __version__
from metreo.core.snapshot import FailureReason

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
_READ_CHUNK = 65_536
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


class Cancellation(Protocol):
    """Sinal registrado por quem chama, com um descritor que acorda o laço."""

    def fileno(self) -> int: ...

    def requested(self) -> int | None: ...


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


def child_env(environ: Mapping[str, str], explicit_dir: str | None) -> dict[str, str]:
    """Só as variáveis da lista; o diretório de `--codex` vai na frente do `PATH`."""
    env = {name: environ[name] for name in _ENV_NAMES if name in environ}
    if explicit_dir is not None:
        current = env.get("PATH")
        env["PATH"] = f"{explicit_dir}{os.pathsep}{current}" if current else explicit_dir
    return env


def encode_message(message: Mapping[str, Any]) -> bytes:
    """Uma linha JSON compacta; `surrogatepass` evita falha com um `id` de texto inválido."""
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    return text.encode("utf-8", "surrogatepass") + b"\n"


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
        else:  # nem o descritor do processo foi aberto: só resta o `SIGKILL`
            _signal_group(process.pid, signal.SIGKILL)
            process.wait()
            process.stdin.close()
            process.stdout.close()


class _Session:
    def __init__(
        self,
        process: subprocess.Popen,
        deadline: float,
        monotonic: Callable[[], float],
        now: Callable[[], datetime],
        cancel: Cancellation | None,
    ) -> None:
        self.process = process
        self.deadline = deadline
        self.monotonic = monotonic
        self.now = now
        self.cancel = cancel
        self.stdin = process.stdin.fileno()
        self.stdout = process.stdout.fileno()
        self.pidfd = os.pidfd_open(process.pid)
        self.selector = selectors.DefaultSelector()
        self.pending = bytearray()  # fila de saída
        self.writing = False
        self.replies = 0
        self.buffer = bytearray()
        self.total = 0
        self.expected = 0
        self.received: RateLimitsRead | None = None

    # -- laço --------------------------------------------------------------------------

    def run(self) -> RateLimitsRead:
        self._check_cancel()
        os.set_blocking(self.stdin, False)
        os.set_blocking(self.stdout, False)
        self.selector.register(self.stdout, selectors.EVENT_READ, "out")
        self.selector.register(self.pidfd, selectors.EVENT_READ, "exit")
        if self.cancel is not None:
            self.selector.register(self.cancel.fileno(), selectors.EVENT_READ, "cancel")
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
        while True:
            self._check_cancel()
            remaining = self.deadline - self.monotonic()
            if remaining <= 0:
                raise CodexFailure(FailureReason.TIMEOUT)
            self._update_write_interest()
            events = self.selector.select(remaining)
            # A saída vem antes do fim do processo: o que ele escreveu antes de sair vale.
            for key, _ in sorted(events, key=lambda event: event[0].data != "out"):
                if key.data == "cancel":
                    _drain(key.fd)
                elif key.data == "in":
                    self._write()
                elif key.data == "out":
                    if self._read():
                        return self.received
                elif key.data == "exit":
                    if self._read_rest():
                        return self.received
                    raise self._ended()

    def _check_cancel(self) -> None:
        if self.cancel is not None:
            signum = self.cancel.requested()
            if signum is not None:
                raise CodexInterrupted(signum)

    # -- escrita -----------------------------------------------------------------------

    def _send(self, message: Mapping[str, Any]) -> None:
        self.pending += encode_message(message)

    def _update_write_interest(self) -> None:
        if self.pending and not self.writing:
            self.selector.register(self.stdin, selectors.EVENT_WRITE, "in")
            self.writing = True
        elif not self.pending and self.writing:
            self.selector.unregister(self.stdin)
            self.writing = False

    def _write(self) -> None:
        try:
            written = os.write(self.stdin, self.pending)
        except BlockingIOError:
            return
        except BrokenPipeError:
            raise self._ended() from None
        del self.pending[:written]

    # -- leitura -----------------------------------------------------------------------

    def _read(self) -> bool:
        """Lê o que houver; devolve verdadeiro com a resposta 1 recebida."""
        try:
            chunk = os.read(self.stdout, _READ_CHUNK)
        except BlockingIOError:
            return False
        if not chunk:
            if self._feed_final():
                return True
            raise self._ended()
        return self._feed(chunk)

    def _read_rest(self) -> bool:
        """Depois que o líder saiu, consome o que ficou no pipe."""
        while True:
            try:
                chunk = os.read(self.stdout, _READ_CHUNK)
            except BlockingIOError:
                return False
            if not chunk:
                return self._feed_final()
            if self._feed(chunk):
                return True

    def _feed(self, chunk: bytes) -> bool:
        self.buffer += chunk
        while True:
            end = self.buffer.find(b"\n")
            if end == -1:
                if len(self.buffer) > MAX_LINE or self.total + len(self.buffer) > MAX_TOTAL:
                    raise CodexFailure(FailureReason.INVALID_RESPONSE)
                return False
            if end > MAX_LINE or self.total + end + 1 > MAX_TOTAL:
                raise CodexFailure(FailureReason.INVALID_RESPONSE)
            line = bytes(self.buffer[:end])
            del self.buffer[: end + 1]
            self.total += end + 1
            if self._handle(line):
                return True  # bytes depois da resposta 1 não contam

    def _feed_final(self) -> bool:
        """Linha final sem `\\n` antes do fim do stdout."""
        if not self.buffer:
            return False
        line = bytes(self.buffer)
        self.buffer.clear()
        if len(line) > MAX_LINE or self.total + len(line) > MAX_TOTAL:
            raise CodexFailure(FailureReason.INVALID_RESPONSE)
        self.total += len(line)
        return self._handle(line)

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
        reply = unsupported_reply(request_id)
        self.replies += len(reply)
        if self.replies > MAX_REPLIES:
            raise CodexFailure(FailureReason.INVALID_RESPONSE)
        self.pending += reply

    # -- fim ---------------------------------------------------------------------------

    def _ended(self) -> CodexFailure:
        """O processo terminou, fechou o stdout ou o stdin quebrou antes da resposta."""
        status = _wait_exit(self.pidfd, self.process.pid, min(TERM_GRACE, self._remaining()))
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
        _signal_group(self.process.pid, signal.SIGTERM)
        _wait_exit(self.pidfd, self.process.pid, TERM_GRACE)
        _signal_group(self.process.pid, signal.SIGKILL)
        self.process.wait()
        self.process.stdout.close()
        os.close(self.pidfd)


def _signal_group(pid: int, signum: int) -> None:
    try:
        os.killpg(pid, signum)
    except ProcessLookupError:
        pass


def _wait_exit(pidfd: int, pid: int, seconds: float) -> int | None:
    """Espera a saída do líder sem recolhê-lo; devolve o código, ou `None`."""
    with selectors.DefaultSelector() as selector:
        selector.register(pidfd, selectors.EVENT_READ)
        if not selector.select(seconds):
            return None
    info = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
    if info is None or info.si_code != os.CLD_EXITED:
        return None
    return info.si_status


def _drain(descriptor: int) -> None:
    try:
        while os.read(descriptor, 512):
            pass
    except BlockingIOError:
        pass
