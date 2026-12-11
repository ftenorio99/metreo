"""Chave de pseudonimização do histórico guardada no Secret Service (SPEC-9)."""

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import replace

from metreo.core.snapshot import Harness, QuotaIdentity
from metreo.storage import files, records, secret_store

_MARKER = "history-key.json"
_CHECK = b"metreo-history-v1\0key-check"
_HEX_KEY = re.compile(r"[0-9a-f]{64}")


class HistoryKeyError(records.StorageError):
    """Chave indisponível, inconsistente ou cofre inacessível."""


def _attributes() -> tuple[str, ...]:
    state = os.fsencode(str(files.state_dir()))
    return (
        "application",
        "metreo",
        "purpose",
        "history-hmac-v1",
        "state",
        hashlib.sha256(state).hexdigest(),
    )


def _lookup() -> bytes | None:
    try:
        value = secret_store.lookup_strict(_attributes(), environ=os.environ)
    except secret_store.SecretStoreError, secret_store.SecretTooLarge, OSError:
        raise HistoryKeyError("cofre indisponível") from None
    if value is None:
        return None
    if _HEX_KEY.fullmatch(value) is None:
        raise HistoryKeyError("chave de histórico inválida")
    return bytes.fromhex(value)


def fingerprint(key: bytes) -> str:
    return hmac.digest(key, _CHECK, "sha256").hex()


def _has_history(directory) -> bool:
    for harness in Harness:
        try:
            (directory / harness.value / "history.json").stat()
        except FileNotFoundError:
            continue
        return True
    return False


def _read_marker(directory) -> str | None:
    path = directory / _MARKER
    try:
        with path.open("rb") as stream:
            value = stream.read(65)
    except FileNotFoundError:
        return None
    if len(value) != 64:
        raise HistoryKeyError("marcador de chave inválido")
    try:
        text = value.decode("ascii")
    except UnicodeDecodeError:
        raise HistoryKeyError("marcador de chave inválido") from None
    if _HEX_KEY.fullmatch(text) is None:
        raise HistoryKeyError("marcador de chave inválido")
    return text


def _check_marker(directory, key: bytes | None) -> None:
    marker = _read_marker(directory)
    if marker is not None and (key is None or not hmac.compare_digest(marker, fingerprint(key))):
        raise HistoryKeyError("chave do histórico indisponível ou divergente")
    if marker is None and _has_history(directory):
        raise HistoryKeyError("marcador de histórico ausente")


def get_key(*, create: bool) -> bytes | None:
    directory = files.state_dir()
    if not create and _read_marker(directory) is None and not _has_history(directory):
        return None
    files.ensure_private_dir(directory)
    with records.lock(directory / "history-key.lock"):
        key = _lookup()
        _check_marker(directory, key)
        marker = _read_marker(directory)
        if key is None:
            if not create:
                return None
            key = secrets.token_bytes(32)
            try:
                secret_store.store(
                    _attributes(), "METREO — chave do histórico", key.hex(), environ=os.environ
                )
            except secret_store.SecretStoreError, OSError:
                raise HistoryKeyError("falha ao gravar chave do histórico") from None
            confirmed = _lookup()
            if confirmed is None or not hmac.compare_digest(key, confirmed):
                raise HistoryKeyError("falha ao confirmar chave do histórico")
        if marker is None and create:
            files.remove_leftovers(directory, prefix=".metreo-history-key-tmp-")
            files.write_atomic(
                directory / _MARKER,
                fingerprint(key).encode("ascii"),
                temp_prefix=".metreo-history-key-tmp-",
            )
        return key


def pseudonymize(identity: QuotaIdentity, key: bytes) -> QuotaIdentity:
    if not isinstance(identity, QuotaIdentity):
        raise ValueError("identidade inválida")

    def digest(field: str, value: str) -> str:
        message = b"metreo-history-v1\0" + field.encode("ascii") + b"\0" + value.encode("utf-8")
        return hmac.digest(key, message, "sha256").hex()

    return replace(
        identity,
        account=None if identity.account is None else digest("account", identity.account),
        limit_group=digest("limit_group", identity.limit_group),
    )
