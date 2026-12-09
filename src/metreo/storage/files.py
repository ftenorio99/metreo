"""Diretório de estado, escrita atômica e travas curtas em disco local (ADR 0002)."""

import fcntl
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

TEMP_PREFIX = ".metreo-tmp-"
_POLL_SECONDS = 0.01


class LockTimeout(OSError):
    """A trava não foi obtida dentro do prazo."""


def state_dir() -> Path:
    """`$XDG_STATE_HOME/metreo`, ou `~/.local/state/metreo` sem um caminho absoluto."""
    base = os.environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(base):
        base = os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(os.path.realpath(os.path.join(base, "metreo")))


def ensure_private_dir(path: Path) -> None:
    """Cria `path` e os ancestrais que faltarem como `0o700`, mesmo com `umask` aberta."""
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir(mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def write_atomic(
    path: Path,
    data: bytes,
    *,
    mode: int = 0o600,
    before_replace: Callable[[], None] | None = None,
    temp_prefix: str = TEMP_PREFIX,
) -> None:
    """Grava por temporário no mesmo diretório, com `fsync`, e renomeia sobre `path`.

    O temporário fica `0o600` enquanto é escrito, pois uma sobra pode conter segredos;
    `mode` só é aplicado logo antes de renomear.
    `before_replace` roda com o temporário já gravado; se levantar, `path` fica intacto.
    """
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=temp_prefix)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)  # a `umask` pode ter restringido mais
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            if before_replace is not None:
                before_replace()
            if mode != 0o600:
                os.fchmod(handle.fileno(), mode)
                os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def remove_leftovers(directory: Path, *, prefix: str = TEMP_PREFIX) -> None:
    """Apaga temporários de execuções mortas. Chame com a trava que protege o diretório."""
    for leftover in directory.glob(f"{prefix}*"):
        leftover.unlink(missing_ok=True)


@contextmanager
def locked(path: Path, deadline: float, *, strict_deadline: bool = False) -> Iterator[None]:
    """Trava exclusiva em um arquivo (criado se faltar) ou em um diretório existente.

    `deadline` é um instante de `time.monotonic()`. O arquivo de trava nunca é apagado.
    """
    if path.is_dir():
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    else:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not path.is_dir():
            os.fchmod(descriptor, 0o600)
        first_attempt = True
        while True:
            if (strict_deadline or not first_attempt) and time.monotonic() >= deadline:
                raise LockTimeout("trava ocupada além do prazo")
            first_attempt = False
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockTimeout("trava ocupada além do prazo") from None
                time.sleep(_POLL_SECONDS)
        yield
    finally:
        os.close(descriptor)
