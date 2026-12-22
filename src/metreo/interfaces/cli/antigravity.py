"""Comando metreo antigravity collect (SPEC-7)."""

import os
import shutil
import signal
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from metreo.collectors import antigravity as collector
from metreo.collectors.antigravity import (
    AntigravityFailure,
    AntigravityInterrupted,
)
from metreo.core.merge import CollectionResult, merge_snapshot
from metreo.core.snapshot import Availability, CollectorStatus, FailureReason, Harness
from metreo.storage import files
from metreo.storage.records import CorruptState
from metreo.storage.snapshots import load_snapshot_strict as load_snapshot
from metreo.storage.snapshots import save_snapshot

LOCK_SECONDS = 5.0
INTERVAL = timedelta(seconds=30)
INTERVAL_AFTER_FAILURE = timedelta(seconds=120)
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
_PATH_KEYS = (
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
)
_PROXY_KEYS = tuple(
    variant
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY")
    for variant in (name, name.lower())
)
_STATE_ERROR = "antigravity: não foi possível acessar o estado do METREO"
_INTERNAL_ERROR = "antigravity: erro interno do METREO"
_CORRUPT_STATE = (
    "antigravity: antigravity/snapshot.json está corrompido ou é de outra versão e foi "
    'preservado; veja "Recuperação de estado local" no README'
)
_INVALID_PATH = "antigravity: o caminho de --agy não é um executável"


class InvalidAgyPath(Exception):
    pass


class _Interrupt(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


class _Signals:
    """Handlers de sinais durante a coleta e descritor de cancelamento para selectors."""

    def __init__(self) -> None:
        self.deferred = False
        self.pending: int | None = None
        self._read = self._write = -1
        self._handlers: dict[int, object] = {}
        self._previous_wakeup = -1

    def install(self) -> None:
        self._read, self._write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self._previous_wakeup = signal.set_wakeup_fd(self._write, warn_on_full_buffer=False)
        for signum in _SIGNALS:
            self._handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, self._handle)

    def _handle(self, signum: int, _frame: object) -> None:
        if self.deferred:
            if self.pending is None:
                self.pending = signum
            return
        raise _Interrupt(signum)

    def fileno(self) -> int:
        return self._read

    def requested(self) -> int | None:
        return self.pending

    def restore(self) -> None:
        if self._read == -1:
            return
        for signum, handler in self._handlers.items():
            signal.signal(signum, handler)
        signal.set_wakeup_fd(self._previous_wakeup)
        os.close(self._read)
        os.close(self._write)
        self._read = self._write = -1


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def validate_explicit(value: str, cwd: str) -> str:
    """Valida --agy sem iniciar processo nem alterar estado."""
    path = Path(value)
    if not path.is_absolute():
        path = Path(cwd) / path
    if not path.is_file() or not os.access(path, os.X_OK):
        raise InvalidAgyPath
    return str(path)


def child_env(source: Mapping[str, str]) -> dict[str, str]:
    """Constrói somente o ambiente permitido para o Antigravity CLI."""
    allowed = {key: source[key] for key in _PATH_KEYS if key in source}
    allowed.update((key, source[key]) for key in _PROXY_KEYS if key in source)
    return allowed


def collect(
    agy: str | None,
    force: bool,
    now: Callable[[], datetime] = _utcnow,
) -> int:
    """Executa uma coleta e retorna o código de saída da CLI."""
    signals = _Signals()
    try:
        signals.install()
        return _collect(agy, force, now, signals)
    except _Interrupt as interrupt:
        _say("antigravity: coleta interrompida")
        return 128 + interrupt.signum
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    finally:
        signals.restore()


def _collect(
    agy: str | None,
    force: bool,
    now: Callable[[], datetime],
    signals: _Signals,
) -> int:
    explicit: str | None = None
    if agy is not None:
        try:
            explicit = validate_explicit(agy, os.getcwd())
        except InvalidAgyPath:
            _say(_INVALID_PATH)
            return 2

    directory = files.state_dir() / Harness.ANTIGRAVITY.value
    with ExitStack() as stack:
        try:
            files.ensure_private_dir(directory)
            stack.enter_context(files.locked(directory / "collect.lock", time.monotonic()))
        except files.LockTimeout:
            _say("antigravity: outra coleta já está em andamento")
            return 0
        except OSError:
            _say(_STATE_ERROR)
            return 1
        return _locked(directory, explicit, force, now, signals)


def _locked(
    directory: Path,
    explicit: str | None,
    force: bool,
    now: Callable[[], datetime],
    signals: _Signals,
) -> int:
    path = directory / "snapshot.json"
    lock = directory / "snapshot.lock"
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            previous = load_snapshot(path, Harness.ANTIGRAVITY)
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError, files.LockTimeout:
        _say(_STATE_ERROR)
        return 1

    if not force and previous is not None and previous.last_attempt_at is not None:
        failed = previous.status is CollectorStatus.FAILED
        interval = INTERVAL_AFTER_FAILURE if failed else INTERVAL
        if timedelta(0) <= now() - previous.last_attempt_at < interval:
            # Só o pulo depois de sucesso é silencioso: falha e ausência não podem parecer êxito.
            if failed:
                _say(
                    "antigravity: coleta pulada: a última tentativa falhou "
                    f"({previous.failure_reason.value}); use --force para tentar de novo"
                )
                return 1
            if previous.status is CollectorStatus.ABSENT:
                _say(
                    "antigravity: coleta pulada: o harness não foi encontrado na última "
                    "tentativa; use --force para tentar de novo"
                )
                return 1
            return 0
    generation = previous.generation if previous is not None else 0
    attempted_at = now()

    result, message = _consult(directory, explicit, attempted_at, generation, now, signals)
    if signals.pending is not None:
        raise _Interrupt(signals.pending)

    signals.restore()
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            files.remove_leftovers(directory)
            stored = load_snapshot(path, Harness.ANTIGRAVITY)
            merged = merge_snapshot(stored, result, now())
            if result.status is CollectorStatus.WAITING and stored is not None:
                merged = replace(
                    merged,
                    metrics=tuple(
                        replace(metric, availability=Availability.UNAVAILABLE)
                        for metric in merged.metrics
                    ),
                )
            if merged is not stored:
                save_snapshot(path, merged)
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError, files.LockTimeout:
        _say(_STATE_ERROR)
        return 1

    if message is not None:
        _say(message)
    return 0 if result.status in (CollectorStatus.OK, CollectorStatus.WAITING) else 1


def _consult(
    directory: Path,
    explicit: str | None,
    attempted_at: datetime,
    generation: int,
    now: Callable[[], datetime],
    signals: _Signals,
) -> tuple[CollectionResult, str | None]:
    executable = explicit or shutil.which("agy", path=os.environ.get("PATH", ""))
    if executable is None:
        result = collector.failure_result(
            CollectorStatus.ABSENT,
            attempted_at=attempted_at,
            generation=generation,
        )
        return result, "antigravity: agy não encontrado no PATH; indique-o com --agy"
    executable = os.path.abspath(executable)

    env = child_env(os.environ)
    signals.deferred = True
    try:
        body, observed_at = collector.read_usage(
            executable,
            cwd=directory,
            env=env,
            timeout=collector.TIMEOUT,
            now=now,
            cancel=signals,
        )
    except AntigravityInterrupted as interrupted:
        raise _Interrupt(interrupted.signum) from None
    except AntigravityFailure as error:
        return _failed(error.reason, attempted_at, generation)
    except Exception:
        return _failed(FailureReason.INTERNAL_ERROR, attempted_at, generation)
    finally:
        signals.deferred = False

    if signals.pending is not None:
        raise _Interrupt(signals.pending)
    try:
        result = collector.build_result(
            body,
            attempted_at=attempted_at,
            observed_at=observed_at,
            generation=generation,
        )
    except Exception:
        return _failed(FailureReason.INTERNAL_ERROR, attempted_at, generation)

    if result.status is CollectorStatus.FAILED:
        reason = result.failure_reason or FailureReason.INTERNAL_ERROR
        return result, _failure_message(reason)
    return result, None


def _failed(
    reason: FailureReason,
    attempted_at: datetime,
    generation: int,
) -> tuple[CollectionResult, str]:
    result = collector.failure_result(
        CollectorStatus.FAILED,
        reason,
        attempted_at=attempted_at,
        generation=generation,
    )
    return result, _failure_message(reason)


def _failure_message(reason: FailureReason) -> str:
    return f"antigravity: falha na coleta ({reason.value})"
