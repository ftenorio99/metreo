"""Preferência das notificações, em `alerts/notifications.json` (issue #68, ADR 0008).

Sem arquivo, estão ligadas. `since` é o instante em que voltaram a ser ligadas: o que ocorreu
antes não é notificado. Um arquivo que não se entende é preservado.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from metreo.core.validation import to_utc
from metreo.storage import files, records
from metreo.storage.snapshots import ReadError

_FIELDS = {"enabled", "since"}


@dataclass(frozen=True)
class Settings:
    enabled: bool = True
    since: datetime | None = None


def _path() -> Path:
    return files.state_dir() / "alerts" / "notifications.json"


@records.sanitize_io
def load() -> Settings:
    entries = records.read_entries(_path())
    if not entries:
        return Settings()
    try:
        (entry,) = entries
        if set(entry) != _FIELDS or type(entry["enabled"]) is not bool:
            raise ValueError
        since = entry["since"]
        if since is not None:
            since = to_utc(datetime.fromisoformat(since), "since")
        return Settings(entry["enabled"], since)
    except TypeError, ValueError, OverflowError:
        raise records.CorruptState("preferência das notificações inválida") from None


def read() -> tuple[Settings | None, ReadError | None]:
    """A preferência em vigor, ou o motivo de não poder ser lida."""
    try:
        return load(), None
    except records.CorruptState:  # subclasse de `OSError`: vem antes
        return None, ReadError.CORRUPT_STATE
    except OSError:
        return None, ReadError.UNREADABLE


@records.sanitize_io
def save(enabled: bool, clock: Callable[[], datetime]) -> Settings:
    """Grava a preferência; repetir a situação em vigor não altera o arquivo."""
    path = _path()
    files.ensure_private_dir(path.parent)
    with records.lock(path.parent / "notifications.lock"):
        current = load()  # um arquivo inválido é preservado
        if current.enabled == enabled:
            return current
        since = to_utc(clock(), "now") if enabled else current.since
        entry = {"enabled": enabled, "since": None if since is None else since.isoformat()}
        records.write_entries(path, [entry])
        return Settings(enabled, since)
