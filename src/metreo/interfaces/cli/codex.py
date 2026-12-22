"""Comando `metreo codex collect` (SPEC-6).

Ordem: validação de `--codex`, diretório e trava single-flight, intervalo mínimo,
localização, consulta, conversão e gravação. Nenhuma mensagem leva texto da fonte.
"""

import os
import signal
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

from metreo.collectors import codex_app_server, codex_cli
from metreo.collectors.codex_app_server import (
    CodexAbsent,
    CodexFailure,
    CodexInterrupted,
    InvalidCodexPath,
)
from metreo.core.merge import CollectionResult, merge_snapshot
from metreo.core.snapshot import CollectorStatus, FailureReason, Harness
from metreo.storage import files
from metreo.storage.records import CorruptState
from metreo.storage.snapshots import load_snapshot_strict as load_snapshot
from metreo.storage.snapshots import save_snapshot

LOCK_SECONDS = 5.0
INTERVAL = timedelta(seconds=30)
INTERVAL_AFTER_FAILURE = timedelta(seconds=120)
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

_INVALID_PATH = {
    "not_executable": "codex: o caminho de --codex não é um executável",
    "colon_in_dir": "codex: o diretório de --codex não pode conter ':'",
}
_STATE_ERROR = "codex: não foi possível acessar o estado do METREO"
_INTERNAL_ERROR = "codex: erro interno do METREO"
_CORRUPT_STATE = (
    "codex: codex_cli/snapshot.json está corrompido ou é de outra versão e foi preservado; "
    'veja "Recuperação de estado local" no README'
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class _Interrupt(BaseException):
    """Sinal recebido sem app-server em execução. `BaseException` para não virar falha."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


class _Signals:
    """Handlers de `SIGTERM`, `SIGINT` e `SIGHUP` do passo 0 ao fim do passo 5.

    Fora da consulta o handler interrompe na hora. Durante a consulta (`deferred`) ele só
    registra o primeiro sinal e acorda o laço pelo `set_wakeup_fd`, sem levantar exceção.
    """

    def __init__(self) -> None:
        self.deferred = False
        self.pending: int | None = None
        self._read = self._write = -1

    def install(self) -> None:
        self._read, self._write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        signal.set_wakeup_fd(self._write, warn_on_full_buffer=False)
        for signum in _SIGNALS:
            signal.signal(signum, self._handle)

    def _handle(self, signum: int, _frame: object) -> None:
        if not self.deferred:
            raise _Interrupt(signum)
        if self.pending is None:
            self.pending = signum

    def fileno(self) -> int:
        return self._read

    def requested(self) -> int | None:
        return self.pending

    def restore(self) -> None:
        """Volta os três sinais ao padrão do sistema (`SIG_DFL`)."""
        if self._read == -1:
            return
        for signum in _SIGNALS:
            signal.signal(signum, signal.SIG_DFL)
        signal.set_wakeup_fd(-1)
        os.close(self._read)
        os.close(self._write)
        self._read = self._write = -1


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def collect(codex: str | None, force: bool, now: Callable[[], datetime] = _utcnow) -> int:
    """Executa uma coleta e devolve o código de saída."""
    signals = _Signals()
    try:
        signals.install()
        return _collect(codex, force, now, signals)
    except _Interrupt as interrupt:
        _say("codex: coleta interrompida")
        return 128 + interrupt.signum
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    finally:
        signals.restore()


def _collect(codex: str | None, force: bool, now: Callable[[], datetime], signals: _Signals) -> int:
    # Passo 0: validação de `--codex`.
    explicit = None
    if codex is not None:
        try:
            explicit = codex_app_server.validate_explicit(codex, os.getcwd())
        except InvalidCodexPath as invalid:
            _say(_INVALID_PATH[invalid.kind])
            return 2

    # Passo 1: diretório e single-flight.
    directory = files.state_dir() / Harness.CODEX_CLI.value
    with ExitStack() as stack:
        try:
            files.ensure_private_dir(directory)
            stack.enter_context(files.locked(directory / "collect.lock", time.monotonic()))
        except files.LockTimeout:
            _say("codex: outra coleta já está em andamento")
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

    # Passo 2: intervalo mínimo, com a trava curta solta antes da consulta.
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            previous = load_snapshot(path, Harness.CODEX_CLI)
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError:
        _say(_STATE_ERROR)
        return 1
    if not force and previous is not None and previous.last_attempt_at is not None:
        failed = previous.status is CollectorStatus.FAILED
        interval = INTERVAL_AFTER_FAILURE if failed else INTERVAL
        if timedelta(0) <= now() - previous.last_attempt_at < interval:
            # Só o pulo depois de sucesso é silencioso: falha e ausência não podem parecer êxito.
            if failed:
                _say(
                    "codex: coleta pulada: a última tentativa falhou "
                    f"({previous.failure_reason.value}); use --force para tentar de novo"
                )
                return 1
            if previous.status is CollectorStatus.ABSENT:
                _say(
                    "codex: coleta pulada: o harness não foi encontrado na última tentativa; "
                    "use --force para tentar de novo"
                )
                return 1
            return 0
    generation = previous.generation if previous is not None else 0

    # Passos 3 a 5: localização, consulta e conversão.
    attempted_at = now()
    result, message = _consult(directory, explicit, attempted_at, generation, now, signals)

    # Passo 6: gravação, com os sinais de volta ao padrão.
    signals.restore()
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            files.remove_leftovers(directory)
            stored = load_snapshot(path, Harness.CODEX_CLI)
            merged = merge_snapshot(stored, result, now())
            if merged is not stored:
                save_snapshot(path, merged)
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError:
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
    def failure(status: CollectorStatus, reason: FailureReason | None = None) -> CollectionResult:
        return codex_cli.failure_result(
            status, reason, attempted_at=attempted_at, generation=generation
        )

    absent_message = (
        "codex: o caminho de --codex deixou de existir"
        if explicit is not None
        else "codex: executável não encontrado no PATH; indique-o com --codex"
    )
    executable = explicit or codex_app_server.find_on_path(os.environ.get("PATH"))
    if executable is None:
        return failure(CollectorStatus.ABSENT), absent_message

    env = codex_app_server.child_env(
        os.environ, os.path.dirname(explicit) if explicit is not None else None
    )
    signals.deferred = True
    failed: tuple[CollectionResult, str] | None = None
    try:
        read = codex_app_server.read_rate_limits(
            executable,
            cwd=directory,
            env=env,
            timeout=codex_app_server.TIMEOUT,
            now=now,
            cancel=signals,
        )
    except CodexInterrupted as interrupted:
        raise _Interrupt(interrupted.signum) from None
    except CodexAbsent:
        failed = failure(CollectorStatus.ABSENT), absent_message
    except CodexFailure as error:
        message = _failure_message(error.reason)
        if error.interpreter_missing:
            message += ": o interpretador do codex (ex.: node) não foi encontrado"
        failed = failure(CollectorStatus.FAILED, error.reason), message
    except Exception:
        reason = FailureReason.INTERNAL_ERROR
        failed = failure(CollectorStatus.FAILED, reason), _failure_message(reason)
    finally:
        signals.deferred = False
    # Um sinal registrado vale também quando a consulta falhou (ex.: chegou durante o
    # encerramento do grupo depois de um timeout): sai com 128 + n, sem gravar.
    if signals.pending is not None:
        raise _Interrupt(signals.pending)
    if failed is not None:
        return failed

    try:
        result = codex_cli.build_result(
            read.result,
            attempted_at=attempted_at,
            observed_at=read.received_at,
            generation=generation,
        )
    except Exception:
        reason = FailureReason.INTERNAL_ERROR
        return failure(CollectorStatus.FAILED, reason), _failure_message(reason)
    if result.status is CollectorStatus.WAITING:
        return result, "codex: a resposta não trouxe nenhuma janela de limite"
    if result.status is CollectorStatus.FAILED:
        return result, _failure_message(result.failure_reason)
    return result, None


def _failure_message(reason: FailureReason) -> str:
    return f"codex: falha na coleta ({reason.value})"
