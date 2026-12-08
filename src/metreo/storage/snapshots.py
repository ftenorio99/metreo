"""Leitura e gravação do `snapshot.json` de um coletor (SPEC-6).

A #9 pode reaproveitar ou substituir este módulo pelo snapshot compartilhado.
"""

import json
from pathlib import Path

from metreo.core.serialization import from_dict, to_dict
from metreo.core.snapshot import CollectorSnapshot, Harness

from . import files


def load_snapshot(path: Path, harness: Harness) -> CollectorSnapshot | None:
    """Snapshot do harness, ou `None` sem arquivo, ilegível, de outra versão ou harness.

    Um erro do sistema operacional na leitura (ex.: permissão) é levantado.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        snapshot = from_dict(json.loads(data.decode("utf-8")))
    except ValueError, TypeError, KeyError, RecursionError:
        return None
    return snapshot if snapshot.harness is harness else None


def save_snapshot(path: Path, snapshot: CollectorSnapshot) -> None:
    text = json.dumps(to_dict(snapshot), ensure_ascii=False, indent=2) + "\n"
    files.write_atomic(path, text.encode("utf-8"))
