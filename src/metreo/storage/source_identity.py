"""Identidade (endpoint e chave) da leitura gravada de um coletor (issue #70, ADR 0009).

Guarda só um HMAC com sal próprio, nunca a chave. O sal é trocado a cada gravação.
"""

import hmac
import re
import secrets
from pathlib import Path

from metreo.storage.records import CorruptState, read_entries, write_entries

_NAME = "source.json"
_DOMAIN = b"metreo-opencode-go-source-v1\0"
_HEX = re.compile(r"[0-9a-f]{64}")


def _fingerprint(salt: bytes, url: str, key: str) -> str:
    message = _DOMAIN + url.encode("utf-8") + b"\0" + key.encode("utf-8")
    return hmac.digest(salt, message, "sha256").hex()


def matches(directory: Path, url: str, key: str) -> bool:
    """Se a leitura gravada veio deste endpoint e desta chave.

    Arquivo ausente, corrompido ou de outra versão vale como identidade diferente. Um erro
    do sistema na leitura é levantado.
    """
    try:
        entries = read_entries(directory / _NAME)
    except CorruptState:  # subclasse de `OSError`: os demais sobem
        return False
    match entries:
        case [{"salt": str(salt), "fingerprint": str(stored), **extra}] if not extra:
            if _HEX.fullmatch(salt) is None or _HEX.fullmatch(stored) is None:
                return False
            return hmac.compare_digest(stored, _fingerprint(bytes.fromhex(salt), url, key))
    return False


def record(directory: Path, url: str, key: str) -> None:
    """Grava a identidade atual, com o diretório já criado e a trava do coletor obtida."""
    salt = secrets.token_bytes(32)
    entry = {"salt": salt.hex(), "fingerprint": _fingerprint(salt, url, key)}
    write_entries(directory / _NAME, [entry])
