"""Limiar do alerta de ritmo, em `alerts/settings.json` (issue #17, ADR 0006).

Lista vazia ou arquivo ausente significa desligado. Um arquivo que não se entende é
preservado: nem a leitura nem a gravação o substituem.
"""

from pathlib import Path

from metreo.storage import files, records
from metreo.storage.snapshots import ReadError

_FIELD = "deficit_threshold"


def _path() -> Path:
    return files.state_dir() / "alerts" / "settings.json"


def valid(value: object) -> bool:
    """Déficit do ICS em pontos percentuais: acima de 1 e até 100. NaN fica de fora."""
    return not isinstance(value, bool) and isinstance(value, (int, float)) and 1 < value <= 100


def parse(text: str) -> float | None:
    """O limiar escrito em `text`, com ponto decimal, ou `None` se ele não vale."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if valid(value) else None


@records.sanitize_io
def load() -> float | None:
    entries = records.read_entries(_path())
    if not entries:
        return None
    match entries:
        case [{**entry}] if set(entry) == {_FIELD} and valid(entry[_FIELD]):
            return float(entry[_FIELD])
    raise records.CorruptState("configuração dos alertas inválida")


def read() -> tuple[float | None, ReadError | None]:
    """O limiar em vigor, ou o motivo de não poder ser lido."""
    try:
        return load(), None
    except records.CorruptState:  # subclasse de `OSError`: vem antes
        return None, ReadError.CORRUPT_STATE
    except OSError:
        return None, ReadError.UNREADABLE


@records.sanitize_io
def save(threshold: float | None) -> None:
    if threshold is not None and not valid(threshold):
        raise ValueError("limiar de déficit inválido")
    path = _path()
    files.ensure_private_dir(path.parent)
    with records.lock(path.parent / "settings.lock"):
        load()  # um arquivo inválido é preservado
        records.write_entries(path, [] if threshold is None else [{_FIELD: threshold}])
