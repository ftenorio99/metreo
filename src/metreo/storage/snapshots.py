"""Leitura e gravação do `snapshot.json` de um coletor (SPEC-6).

A #9 pode reaproveitar ou substituir este módulo pelo snapshot compartilhado.
"""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from metreo.core.serialization import from_dict, to_dict
from metreo.core.snapshot import CollectorSnapshot, Harness

from . import files
from .records import CorruptState


def load_snapshot(path: Path, harness: Harness) -> CollectorSnapshot | None:
    """Snapshot do harness, ou `None` sem arquivo, ilegível, de outra versão ou harness.

    Um erro do sistema operacional na leitura (ex.: permissão) é levantado.
    """
    try:
        return load_snapshot_strict(path, harness)
    except CorruptState:
        return None


def load_snapshot_strict(path: Path, harness: Harness) -> CollectorSnapshot | None:
    """Distingue snapshot ausente de estado corrompido, sem divulgar conteúdo."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        snapshot = from_dict(json.loads(data.decode("utf-8")))
        if snapshot.harness is not harness:
            raise ValueError
        return snapshot
    except ValueError, TypeError, KeyError, RecursionError:
        raise CorruptState("snapshot inválido") from None


class ReadError(StrEnum):
    CORRUPT_STATE = "corrupt_state"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class SnapshotRead:
    """Snapshot de um harness, a ausência dele (os dois campos `None`) ou o erro de leitura."""

    snapshot: CollectorSnapshot | None = None
    error: ReadError | None = None


def read_all(state: Path) -> dict[Harness, SnapshotRead]:
    """Lê o snapshot de cada harness sem trava, pois a gravação é atômica.

    A falha na leitura de um não afeta os outros.
    """
    reads = {}
    for harness in Harness:
        try:
            snapshot = load_snapshot_strict(state / harness.value / "snapshot.json", harness)
            reads[harness] = SnapshotRead(snapshot)
        except CorruptState:  # subclasse de `OSError`: vem antes
            reads[harness] = SnapshotRead(error=ReadError.CORRUPT_STATE)
        except OSError:
            reads[harness] = SnapshotRead(error=ReadError.UNREADABLE)
    return reads


def save_snapshot(path: Path, snapshot: CollectorSnapshot) -> None:
    text = json.dumps(to_dict(snapshot), ensure_ascii=False, indent=2) + "\n"
    files.write_atomic(path, text.encode("utf-8"))
