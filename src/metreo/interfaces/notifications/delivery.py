"""Entrega os eventos do motor de alertas como notificações (issue #68, ADR 0008).

Cada passo só roda se o anterior deixou evento a entregar e não falhou. O evento é
reivindicado antes do envio: sai no máximo uma vez, mesmo que o envio falhe. Nenhum aviso
leva o texto de uma exceção, um caminho ou o conteúdo da notificação.
"""

import json
import os
import signal
import subprocess
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path

from metreo.core.alerts import AlertError, AlertEvent
from metreo.intelligence.presentation import notification_texts
from metreo.storage import dedup, files, notification_settings, records

PYTHON = "/usr/bin/python3"  # o Python para o qual o Ubuntu compila o `gi` (ADR 0007)
BACKEND = str(Path(__file__).with_name("backend.py"))
CHECK_SECONDS = 3.0
SEND_SECONDS = 5.0
MAX_AGE = timedelta(hours=1)
# O GNOME Shell guarda no máximo 10 notificações por origem.
MAX_PER_DELIVERY = 10
_ENVIRONMENT = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

UNAVAILABLE = "alertas: notificações indisponíveis neste ambiente"
NOT_DELIVERED = "alertas: notificação não entregue"

Run = Callable[[str, bytes, float], bool]


def run_backend(action: str, payload: bytes, timeout: float) -> bool:
    """Roda o auxiliar; diz se ele terminou com 0 dentro do prazo.

    Um sinal tratado por quem chama atravessa daqui, depois de o auxiliar ser encerrado.
    """
    environment = {name: os.environ[name] for name in _ENVIRONMENT if name in os.environ}
    # Um sinal entre a criação do processo e a atribuição deixaria o auxiliar órfão.
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, _SIGNALS)
    process = None
    try:
        process = subprocess.Popen(
            [PYTHON, "-I", BACKEND, action],
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        process.communicate(payload, timeout=timeout)
        return process.returncode == 0
    except OSError, subprocess.TimeoutExpired:
        return False
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def _suspended(error: OSError) -> str:
    match error:
        case records.CorruptState():
            code = AlertError.CORRUPT_STATE
        case records.StorageLimit():
            code = AlertError.STORAGE_LIMIT
        case files.LockTimeout():
            code = AlertError.LOCK_TIMEOUT
        case _:
            code = AlertError.UNREADABLE
    return f"alertas: notificações suspensas ({code.value})"


def deliver(
    events: Iterable[AlertEvent], clock: Callable[[], datetime], *, run: Run | None = None
) -> list[str]:
    """Notifica os eventos pendentes e devolve os avisos a imprimir, na ordem em que ocorreram."""
    run = run_backend if run is None else run
    settings, error = notification_settings.read()
    if error is not None:
        return [
            f"alertas: notificações não enviadas, preferência indisponível ({error.value}); "
            'veja "Recuperação de estado local" no README'
        ]
    if not settings.enabled:
        return []
    now = clock()
    recent = sorted(
        (
            event
            for event in events
            if now - event.at <= MAX_AGE and (settings.since is None or event.at >= settings.since)
        ),
        key=lambda event: (event.at, event.id),
    )
    if not recent:
        return []
    try:
        unclaimed = set(dedup.unclaimed([event.id for event in recent], now))
    except OSError as failure:
        return [_suspended(failure)]
    pending = [event for event in recent if event.id in unclaimed]
    if not pending:
        return []
    if not run("check", b"", CHECK_SECONDS):
        return [UNAVAILABLE]

    notices = []
    claimed: list[AlertEvent] = []
    for event in pending:
        if len(claimed) == MAX_PER_DELIVERY:
            break
        try:
            if dedup.claim(event.id, clock()):
                claimed.append(event)
        except OSError as failure:
            notices.append(_suspended(failure))
            break
    if claimed:
        texts = [notification_texts(event) for event in claimed]
        messages = [{"title": title, "body": body} for title, body in texts]
        if not run("send", json.dumps(messages).encode(), SEND_SECONDS):
            notices.append(NOT_DELIVERED)
    return notices
