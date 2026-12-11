"""Primitivas para arquivos versionados e limitados (SPEC-9)."""

import json
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path

from metreo.storage import files

MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 10_000
RETENTION = timedelta(days=30)
LOCK_SECONDS = 5


class StorageError(OSError):
    """Falha sanitizada de persistência."""


class CorruptState(StorageError):
    """Estado inválido ou desconhecido que exige recuperação explícita."""


class StorageLimit(StorageError):
    """Limite de armazenamento atingido."""


def sanitize_io(function):
    """Impede a propagação de detalhes do sistema de arquivos aos consumidores."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except StorageError, files.LockTimeout:
            raise
        except OSError:
            raise StorageError("falha ao acessar estado") from None

    return wrapped


def read_entries(path: Path, *, key_check: str | None = None) -> list:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return []
    if len(raw) > MAX_BYTES:
        raise CorruptState("estado inválido")
    try:
        doc = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(doc, dict)
            or set(doc)
            != (
                {"schema_version", "entries", "key_check"}
                if key_check
                else {"schema_version", "entries"}
            )
            or type(doc["schema_version"]) is not int
            or doc["schema_version"] != 1
            or not isinstance(doc["entries"], list)
            or len(doc["entries"]) > MAX_ENTRIES
            or (key_check is not None and doc["key_check"] != key_check)
        ):
            raise ValueError
        return doc["entries"]
    except UnicodeError, ValueError, RecursionError:
        raise CorruptState("estado inválido") from None


def write_entries(path: Path, entries: list, *, key_check: str | None = None) -> None:
    doc = {"schema_version": 1, "entries": entries}
    if key_check is not None:
        doc["key_check"] = key_check
    raw = (json.dumps(doc, ensure_ascii=True) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise StorageLimit("limite de armazenamento atingido")
    prefix = f".metreo-{path.stem}-tmp-"
    files.remove_leftovers(path.parent, prefix=prefix)
    files.write_atomic(path, raw, temp_prefix=prefix)


def lock(path: Path):
    return files.locked(path, time.monotonic() + LOCK_SECONDS, strict_deadline=True)
