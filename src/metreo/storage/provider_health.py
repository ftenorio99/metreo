"""Cache compartilhado da saúde dos provedores, um arquivo por provedor (issue #14).

Só quem segura a trava *single-flight* do provedor grava, e a escrita é atômica: a leitura
dispensa trava (ADR 0002).
"""

import json
from dataclasses import dataclass
from pathlib import Path

from metreo.core.provider_health import (
    Provider,
    ProviderHealth,
    from_dict,
    no_source_health,
    to_dict,
)

from . import files
from .records import CorruptState
from .snapshots import ReadError


def directory(state: Path, provider: Provider) -> Path:
    return state / "provider_health" / provider.value


def load(state: Path, provider: Provider) -> ProviderHealth | None:
    """O registro do provedor, ou `None` sem arquivo.

    Levanta `CorruptState` para conteúdo inválido ou de outra versão, e `OSError` para um
    arquivo ilegível.
    """
    try:
        data = (directory(state, provider) / "health.json").read_bytes()
    except FileNotFoundError:
        return None
    try:
        health = from_dict(json.loads(data.decode("utf-8")))
        if health.provider is not provider:
            raise ValueError
        return health
    except ValueError, TypeError, KeyError, OverflowError, RecursionError:
        raise CorruptState("saúde do provedor inválida") from None


def save(state: Path, health: ProviderHealth) -> None:
    """Grava com o diretório do provedor já criado e a trava *single-flight* obtida."""
    target = directory(state, health.provider)
    files.remove_leftovers(target)
    text = json.dumps(to_dict(health), ensure_ascii=False, indent=2) + "\n"
    files.write_atomic(target / "health.json", text.encode("utf-8"))


@dataclass(frozen=True)
class HealthRead:
    """Registro de um provedor, a ausência dele (os dois campos `None`) ou o erro."""

    health: ProviderHealth | None = None
    error: ReadError | None = None


def read_all(state: Path) -> dict[Provider, HealthRead]:
    """Os quatro provedores, sem rede nem trava; o erro de um não afeta os outros."""
    reads = {}
    for provider in Provider:
        if provider is Provider.GOOGLE:  # sem fonte: não há arquivo a ler
            reads[provider] = HealthRead(no_source_health(provider))
            continue
        try:
            reads[provider] = HealthRead(load(state, provider))
        except CorruptState:  # subclasse de `OSError`: vem antes
            reads[provider] = HealthRead(error=ReadError.CORRUPT_STATE)
        except OSError:
            reads[provider] = HealthRead(error=ReadError.UNREADABLE)
    return reads
