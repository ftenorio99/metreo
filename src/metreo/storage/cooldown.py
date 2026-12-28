"""Cooldown de um destino HTTP depois de um 429, um arquivo por coletor (issue #70, ADR 0009).

Grava o início, e não o fim: um relógio corrigido não gera uma espera longa. Quem grava
segura a trava *single-flight* do coletor; a leitura dispensa trava (ADR 0002).
"""

import hashlib
import math
from datetime import datetime, timedelta
from pathlib import Path

from metreo.storage.records import CorruptState, read_entries, write_entries

COOLDOWN = timedelta(seconds=300)
_NAME = "cooldown.json"


def _endpoint(urls: tuple[str, ...]) -> str:
    return hashlib.sha256("\n".join(urls).encode("utf-8")).hexdigest()


def start(directory: Path, urls: tuple[str, ...], now: datetime) -> None:
    """Inicia um período em `now`; o diretório já existe."""
    entry = {"endpoint": _endpoint(urls), "started_at": now.isoformat()}
    write_entries(directory / _NAME, [entry])


def active_until(directory: Path, urls: tuple[str, ...], now: datetime) -> datetime | None:
    """O fim do período em curso para estes URLs, ou `None`.

    Levanta `CorruptState` para conteúdo inválido ou de outra versão, e `OSError` para um
    arquivo ilegível. Quem chama decide.
    """
    entries = read_entries(directory / _NAME)
    if not entries:
        return None
    endpoint, started_at = _parse(entries)
    if endpoint != _endpoint(urls) or not timedelta(0) <= now - started_at < COOLDOWN:
        return None
    return started_at + COOLDOWN


def _parse(entries: list) -> tuple[str, datetime]:
    try:
        (entry,) = entries
        if set(entry) != {"endpoint", "started_at"} or not isinstance(entry["endpoint"], str):
            raise ValueError
        started_at = datetime.fromisoformat(entry["started_at"])
        if started_at.utcoffset() is None:
            raise ValueError
    except TypeError, ValueError:
        raise CorruptState("estado inválido") from None
    return entry["endpoint"], started_at


def remaining_seconds(until: datetime, now: datetime) -> int:
    """Segundos até o fim do período, arredondados para cima."""
    return math.ceil((until - now).total_seconds())
