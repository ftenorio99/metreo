"""Reivindicação persistente de identificadores de alerta (SPEC-9)."""

import re
from datetime import datetime

from metreo.core.validation import to_utc
from metreo.storage import files, records

_ID = re.compile(r"[0-9a-f]{64}")


def _active(entries: list, now: datetime) -> dict[str, datetime]:
    """Os identificadores ainda reivindicados, depois de validar o conteúdo inteiro."""
    found = {}
    try:
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "at"}:
                raise ValueError
            identifier = entry["id"]
            if not isinstance(identifier, str) or _ID.fullmatch(identifier) is None:
                raise ValueError
            moment = to_utc(datetime.fromisoformat(entry["at"]), "at")
            # Um instante gravado posterior a now indica relógio que regrediu, não
            # corrupção: o identificador continua reivindicado.
            if identifier in found:
                raise ValueError
            found[identifier] = moment
    except TypeError, ValueError, OverflowError:
        raise records.CorruptState("deduplicação inválida") from None
    return {key: moment for key, moment in found.items() if moment >= now - records.RETENTION}


@records.sanitize_io
def unclaimed(event_ids: list[str], now: datetime) -> list[str]:
    """Os que ainda não foram reivindicados. Só lê: sem trava e sem criar nada.

    A gravação é atômica, e quem garante a entrega única é `claim`, que confere de novo.
    """
    path = files.state_dir() / "alerts" / "dedup.json"
    active = _active(records.read_entries(path), to_utc(now, "now"))
    return [event_id for event_id in event_ids if event_id not in active]


@records.sanitize_io
def claim(event_id: str, now: datetime) -> bool:
    if not isinstance(event_id, str) or _ID.fullmatch(event_id) is None:
        raise ValueError("identificador inválido")
    now = to_utc(now, "now")
    directory = files.state_dir() / "alerts"
    files.ensure_private_dir(directory)
    with records.lock(directory / "dedup.lock"):
        path = directory / "dedup.json"
        active = _active(records.read_entries(path), now)
        if event_id in active:
            return False
        if len(active) >= records.MAX_ENTRIES:
            raise records.StorageLimit("limite de deduplicação atingido")
        active[event_id] = now
        output = [{"id": key, "at": moment.isoformat()} for key, moment in sorted(active.items())]
        records.write_entries(path, output)
        return True
