"""Comando `metreo health collect`: consulta a saúde pública dos provedores (issue #14).

Cada provedor roda numa thread `daemon`, com a sua trava *single-flight*, e grava assim que
termina. Os sinais são tratados na thread principal. Nenhuma mensagem leva texto da fonte.
"""

import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from metreo.collectors import provider_status
from metreo.collectors.provider_status import ProviderStatusFailure, Source
from metreo.core.provider_health import Provider, QueryResult, failed_health
from metreo.core.snapshot import FailureReason
from metreo.storage import cooldown, files, provider_health
from metreo.storage.records import CorruptState
from metreo.storage.snapshots import ReadError

INTERVAL = timedelta(seconds=120)
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _say(provider: Provider | None, message: str) -> None:
    prefix = "health" if provider is None else f"health: {provider.value}"
    sys.stderr.write(f"{prefix}: {message}\n")  # uma escrita só: há várias threads
    sys.stderr.flush()


class _Interrupt(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _handle(signum: int, _frame: object) -> None:
    raise _Interrupt(signum)


def collect(
    provider: str | None,
    force: bool,
    now: Callable[[], datetime] = _utcnow,
    sources: Mapping[Provider, Source] | None = None,
) -> int:
    """Consulta um provedor ou todos com fonte. `sources` só existe para os testes."""
    sources = provider_status.SOURCES if sources is None else sources
    previous = {}
    try:
        for signum in _SIGNALS:
            previous[signum] = signal.signal(signum, _handle)
        return _collect(provider, force, now, sources)
    except _Interrupt as interrupt:
        _say(None, "coleta interrompida")
        return 128 + interrupt.signum
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _collect(
    provider: str | None,
    force: bool,
    now: Callable[[], datetime],
    sources: Mapping[Provider, Source],
) -> int:
    if provider is None:
        selected = list(sources)
    else:
        chosen = Provider(provider)
        selected = [chosen] if chosen in sources else []
        if not selected:
            _say(chosen, "sem fonte pública oficial (no_source)")

    failed: dict[Provider, bool] = {}

    def run(target: Provider) -> None:
        try:
            failed[target] = _provider(sources[target], force, now)
        except Exception:
            _say(target, f"erro interno do METREO ({FailureReason.INTERNAL_ERROR.value})")

    threads = [threading.Thread(target=run, args=(target,), daemon=True) for target in selected]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Sem resultado, a thread terminou num erro interno.
    return 1 if any(failed.get(target, True) for target in selected) else 0


def _provider(source: Source, force: bool, now: Callable[[], datetime]) -> bool:
    """Coleta um provedor; devolve se ele falhou."""
    provider = source.provider
    state = files.state_dir()
    directory = provider_health.directory(state, provider)
    try:
        files.ensure_private_dir(directory)
        with files.locked(directory / "collect.lock", time.monotonic()):
            return _locked(state, source, force, now)
    except files.LockTimeout:
        _say(provider, "outra coleta já está em andamento")
        return False
    except CorruptState:
        _say(
            provider,
            f"provider_health/{provider.value}/health.json está corrompido ou é de outra "
            f"versão e foi preservado ({ReadError.CORRUPT_STATE.value}); "
            'veja "Recuperação de estado local" no README',
        )
        return True
    except OSError:
        _say(
            provider, f"não foi possível acessar o estado do METREO ({ReadError.UNREADABLE.value})"
        )
        return True


def _locked(state: Path, source: Source, force: bool, now: Callable[[], datetime]) -> bool:
    provider = source.provider
    previous = provider_health.load(state, provider)
    directory = provider_health.directory(state, provider)
    checked_at = now()
    try:
        until = cooldown.active_until(directory, source.urls, checked_at)
    except CorruptState:  # descartável: o próximo 429 o substitui
        until = None
    if until is not None:
        _say(
            provider,
            "consulta adiada: limite de requisições atingido (http_429); "
            f"nova tentativa em {cooldown.remaining_seconds(until, checked_at)} s",
        )
        return True
    if not force and previous is not None and previous.last_attempt_at is not None:
        if timedelta(0) <= now() - previous.last_attempt_at < INTERVAL:
            # Só o pulo depois de sucesso é silencioso: uma falha não pode parecer êxito.
            if previous.result is not QueryResult.FAILED:
                return False
            _say(
                provider,
                "consulta pulada: a última tentativa falhou "
                f"({previous.failure_reason.value}); use --force para tentar de novo",
            )
            return True

    attempted_at = now()
    rate_limited = False
    try:
        health = provider_status.fetch_health(source, attempted_at=attempted_at, now=now)
    except ProviderStatusFailure as error:
        health = failed_health(provider, previous, error.reason, attempted_at)
        rate_limited = error.rate_limited
    except Exception:
        health = failed_health(provider, previous, FailureReason.INTERNAL_ERROR, attempted_at)
    try:
        if rate_limited:
            cooldown.start(directory, source.urls, now())
    finally:
        # Mesmo sem o cooldown gravado, a falha fica registrada e vale o intervalo mínimo.
        provider_health.save(state, health)

    if health.failure_reason is None:
        return False
    _say(provider, f"falha na consulta ({health.failure_reason.value})")
    return True
