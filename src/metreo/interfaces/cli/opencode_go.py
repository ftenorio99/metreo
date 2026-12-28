"""Comandos `metreo opencode-go collect` e `metreo opencode-go key` (SPEC-8).

Ordem da coleta: diretório e trava single-flight, cooldown ou intervalo mínimo, chave,
identidade da leitura, consulta, conversão e gravação. Nenhuma mensagem leva texto da fonte,
e a chave nunca é impressa.
"""

import getpass
import os
import signal
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path

from metreo.collectors import opencode_go, secret_store
from metreo.collectors.opencode_go import (
    KeyProblem,
    KeyResolution,
    KeySource,
    OpenCodeGoFailure,
    Route,
)
from metreo.core.merge import CollectionResult, discard_readings, merge_snapshot
from metreo.core.snapshot import CollectorStatus, FailureReason, Harness
from metreo.storage import cooldown, files, source_identity
from metreo.storage.records import CorruptState
from metreo.storage.snapshots import load_snapshot_strict as load_snapshot
from metreo.storage.snapshots import save_snapshot

LOCK_SECONDS = 5.0
INTERVAL = timedelta(seconds=30)
INTERVAL_AFTER_FAILURE = timedelta(seconds=120)
PROMPT = "Chave de API do OpenCode Go: "
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

_STATE_ERROR = "opencode-go: não foi possível acessar o estado do METREO"
_INTERNAL_ERROR = "opencode-go: erro interno do METREO"
_CORRUPT_STATE = (
    "opencode-go: opencode_go/snapshot.json está corrompido ou é de outra versão e foi "
    'preservado; veja "Recuperação de estado local" no README'
)
_AUTH = "opencode-go: falha na coleta (auth_error): "
_KEY_FAILURE = {
    KeyProblem.MISSING: _AUTH
    + "nenhuma chave configurada; use 'metreo opencode-go key set' ou "
    + opencode_go.ENV_VAR,
    KeyProblem.INVALID: _AUTH + "a chave configurada é inválida",
    KeyProblem.STORE_UNAVAILABLE: _AUTH
    + "cofre de segredos indisponível; sem cofre, use "
    + opencode_go.ENV_VAR,
}
_CANCELLED = "opencode-go: operação cancelada"
_NO_STORE = "opencode-go: cofre de segredos indisponível; sem cofre, use " + opencode_go.ENV_VAR
_REJECTED = _AUTH + "a chave foi recusada pelo OpenCode Go"
_ORIGIN = {KeySource.VARIABLE: "variável", KeySource.STORE: "cofre"}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _say(message: str) -> None:
    print(message, file=sys.stderr)


class _Interrupt(BaseException):
    """Sinal recebido do passo 1 ao 5. `BaseException` para não virar falha de coleta."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _handle(signum: int, _frame: object) -> None:
    raise _Interrupt(signum)


def _install_signals() -> None:
    for signum in _SIGNALS:
        signal.signal(signum, _handle)


def _default_signals() -> None:
    for signum in _SIGNALS:
        signal.signal(signum, signal.SIG_DFL)


# --- collect -----------------------------------------------------------------------------


def collect(force: bool, now: Callable[[], datetime] = _utcnow, route: Route | None = None) -> int:
    """Executa uma coleta e devolve o código de saída. `route` só existe para os testes."""
    try:
        _install_signals()
        return _collect(force, now, route)
    except _Interrupt as interrupt:
        _say("opencode-go: coleta interrompida")
        return 128 + interrupt.signum
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    finally:
        _default_signals()


def _collect(force: bool, now: Callable[[], datetime], route: Route | None) -> int:
    # Passo 1: diretório e single-flight.
    directory = files.state_dir() / Harness.OPENCODE_GO.value
    with ExitStack() as stack:
        try:
            files.ensure_private_dir(directory)
            stack.enter_context(files.locked(directory / "collect.lock", time.monotonic()))
        except files.LockTimeout:
            _say("opencode-go: outra coleta já está em andamento")
            return 0
        except OSError:
            _say(_STATE_ERROR)
            return 1
        return _locked(directory, force, now, route)


def _locked(directory: Path, force: bool, now: Callable[[], datetime], route: Route | None) -> int:
    path = directory / "snapshot.json"
    lock = directory / "snapshot.lock"

    target = route if route is not None else opencode_go.ROUTES[0]
    urls = (target.url,)

    # Passo 2: cooldown ou intervalo mínimo, com a trava curta solta antes da consulta.
    checked_at = now()
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            previous = load_snapshot(path, Harness.OPENCODE_GO)
        try:
            until = cooldown.active_until(directory, urls, checked_at)
        except CorruptState:  # descartável: o próximo 429 o substitui
            until = None
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError:
        _say(_STATE_ERROR)
        return 1
    if (
        until is None
        and not force
        and previous is not None
        and previous.last_attempt_at is not None
    ):
        failed = previous.status is CollectorStatus.FAILED
        interval = INTERVAL_AFTER_FAILURE if failed else INTERVAL
        if timedelta(0) <= now() - previous.last_attempt_at < interval:
            # Só o pulo depois de sucesso é silencioso: uma falha não pode parecer êxito.
            if failed:
                _say(
                    "opencode-go: coleta pulada: a última tentativa falhou "
                    f"({previous.failure_reason.value}); use --force para tentar de novo"
                )
                return 1
            return 0
    generation = previous.generation if previous is not None else 0

    # Passo 3: chave.
    attempted_at = now()
    try:
        resolution = opencode_go.resolve_key(os.environ)
    except Exception:
        resolution = None

    # Passo 4: a leitura gravada tem de ser desta chave e deste endpoint, antes da rede.
    if resolution is not None and resolution.key is not None:
        try:
            if not source_identity.matches(directory, target.url, resolution.key):
                with files.locked(lock, time.monotonic() + LOCK_SECONDS):
                    files.remove_leftovers(directory)
                    stored = load_snapshot(path, Harness.OPENCODE_GO)
                    if stored is not None:
                        discarded = discard_readings(stored, attempted_at)
                        save_snapshot(path, discarded)
                        generation = discarded.generation
                # Só depois do snapshot: uma interrupção aqui repete o descarte.
                source_identity.record(directory, target.url, resolution.key)
        except CorruptState:
            _say(_CORRUPT_STATE)
            return 1
        except OSError:
            _say(_STATE_ERROR)
            return 1

    # Passo 5: em cooldown, nada de rede, mesmo com `--force` ou com problema na chave.
    if until is not None:
        _say(
            "opencode-go: coleta adiada: limite de requisições atingido (http_429); "
            f"nova tentativa em {cooldown.remaining_seconds(until, checked_at)} s"
        )
        return 1

    # Passo 6: consulta e conversão.
    result, message, rate_limited = _consult(resolution, attempted_at, generation, now, target)

    # Passo 7: gravação, com os sinais de volta ao padrão. O cooldown vem antes.
    _default_signals()
    cooldown_failed = False
    if rate_limited:
        try:
            cooldown.start(directory, urls, now())
        except OSError:
            cooldown_failed = True
    try:
        with files.locked(lock, time.monotonic() + LOCK_SECONDS):
            files.remove_leftovers(directory)
            stored = load_snapshot(path, Harness.OPENCODE_GO)
            merged = merge_snapshot(stored, result, now())
            if merged is not stored:
                save_snapshot(path, merged)
    except CorruptState:
        _say(_CORRUPT_STATE)
        return 1
    except OSError:
        _say(_STATE_ERROR)
        return 1

    if cooldown_failed:
        _say(_STATE_ERROR)
        return 1
    if message is not None:
        _say(message)
    return 0 if result.status in (CollectorStatus.OK, CollectorStatus.WAITING) else 1


def _consult(
    resolution: KeyResolution | None,
    attempted_at: datetime,
    generation: int,
    now: Callable[[], datetime],
    target: Route,
) -> tuple[CollectionResult, str | None, bool]:
    """Resultado, mensagem e se a API respondeu 429. `resolution` é `None` se ela falhou."""

    def failure(reason: FailureReason) -> CollectionResult:
        return opencode_go.failure_result(reason, attempted_at=attempted_at, generation=generation)

    internal = FailureReason.INTERNAL_ERROR
    if resolution is None:
        return failure(internal), _failure_message(internal), False
    if resolution.problem is not None:
        return failure(FailureReason.AUTH_ERROR), _KEY_FAILURE[resolution.problem], False
    try:
        assert resolution.key is not None
        read = opencode_go.fetch_usage(resolution.key, target, now=now)
    except OpenCodeGoFailure as error:
        message = _REJECTED if error.rejected else _failure_message(error.reason)
        return failure(error.reason), message, error.rate_limited
    except Exception:
        return failure(internal), _failure_message(internal), False

    try:
        result = target.convert(
            read.body,
            attempted_at=attempted_at,
            observed_at=read.received_at,
            generation=generation,
        )
    except Exception:
        return failure(internal), _failure_message(internal), False
    if result.status is CollectorStatus.WAITING:
        return result, "opencode-go: a resposta não trouxe nenhuma janela de limite", False
    if result.status is CollectorStatus.FAILED:
        return result, _failure_message(result.failure_reason), False
    return result, None, False


def _failure_message(reason: FailureReason) -> str:
    return f"opencode-go: falha na coleta ({reason.value})"


# --- key ---------------------------------------------------------------------------------


def _cancellable(command: Callable[[], int]) -> Callable[[], int]:
    """Ctrl+C em qualquer ponto do comando, inclusive no `secret-tool` e na sonda."""

    @wraps(command)
    def run() -> int:
        try:
            return command()
        except KeyboardInterrupt:
            _say(_CANCELLED)
            return 130

    return run


def _probe_after_failure() -> bool | None:
    """Depois de uma falha: se a chave está ausente, ou `None` com o cofre indisponível."""
    try:
        return secret_store.is_absent(opencode_go.ATTRIBUTES, environ=os.environ)
    except secret_store.SecretStoreError:
        return None


@_cancellable
def key_set() -> int:
    """Lê a chave sem eco (terminal) ou do stdin e a grava no cofre."""
    if sys.stdin.isatty():
        try:
            value = getpass.getpass(PROMPT)
        except EOFError:
            _say(_CANCELLED)
            return 2
    else:
        data = sys.stdin.buffer.read(secret_store.MAX_SECRET_BYTES + 1)
        if len(data) > secret_store.MAX_SECRET_BYTES:
            _say("opencode-go: chave inválida")
            return 2
        value = data.decode("utf-8", "surrogateescape")
        if value.endswith("\r\n"):
            value = value[:-2]
        elif value.endswith("\n"):
            value = value[:-1]
    if not opencode_go.valid_key(value):
        _say("opencode-go: chave inválida")
        return 2
    try:
        secret_store.store(opencode_go.ATTRIBUTES, opencode_go.LABEL, value, environ=os.environ)
    except secret_store.SecretStoreUnavailable:
        _say(_NO_STORE)
        return 1
    except secret_store.SecretStoreError:
        if _probe_after_failure() is None:
            _say(_NO_STORE)
        else:
            _say("opencode-go: não foi possível gravar no cofre de segredos")
        return 1
    message = "opencode-go: chave gravada no cofre de segredos"
    if os.environ.get(opencode_go.ENV_VAR):
        message += f"; {opencode_go.ENV_VAR} continua prevalecendo"
    print(message)
    return 0


@_cancellable
def key_clear() -> int:
    """Remove do cofre a entrada do METREO."""
    try:
        secret_store.clear(opencode_go.ATTRIBUTES, environ=os.environ)
    except secret_store.SecretStoreUnavailable:
        _say(_NO_STORE)
        return 1
    except secret_store.SecretStoreError:
        match _probe_after_failure():
            case None:
                _say(_NO_STORE)
            case True:
                _say("opencode-go: nenhuma chave do METREO no cofre")
            case False:
                _say("opencode-go: não foi possível remover a chave do cofre de segredos")
        return 1
    print("opencode-go: chave removida do cofre de segredos")
    return 0


@_cancellable
def key_status() -> int:
    """Informa de onde a chave viria, sem mostrá-la e sem chamar a API."""
    resolution = opencode_go.resolve_key(os.environ)
    match resolution.problem:
        case None if resolution.source is KeySource.VARIABLE:
            print(f"opencode-go: chave na variável {opencode_go.ENV_VAR}")
            return 0
        case None:
            print("opencode-go: chave no cofre de segredos")
            return 0
        case KeyProblem.INVALID:
            origin = _ORIGIN[resolution.source]
            print(f"opencode-go: a chave configurada é inválida ({origin})")
        case KeyProblem.MISSING:
            print("opencode-go: nenhuma chave configurada")
        case KeyProblem.STORE_UNAVAILABLE:
            print(
                f"opencode-go: cofre de segredos indisponível e {opencode_go.ENV_VAR} não definida"
            )
    return 1
