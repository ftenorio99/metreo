"""Cofre de segredos do sistema pelo `secret-tool` da libsecret (SPEC-8).

O segredo nunca vai em `argv`: sai do `lookup` pelo stdout em pipe e entra no `store` pelo
stdin. O `secret-tool` recebe só as variáveis necessárias para achar o D-Bus da sessão, e
um prazo estourado ou uma interrupção matam o processo antes de a função sair.
"""

import os
import selectors
import shutil
import subprocess
import time
from collections.abc import Mapping, Sequence

MAX_SECRET_BYTES = 65_536
LOOKUP_TIMEOUT = 5.0
WRITE_TIMEOUT = 30.0
_ALLOWED_ENV = ("PATH", "HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "LANG", "LC_ALL")
_CHUNK = 65_536


class SecretStoreError(Exception):
    """O cofre recusou a operação ou respondeu com erro."""


class SecretStoreUnavailable(SecretStoreError):
    """Sem `secret-tool` executável no `PATH`, ou prazo estourado."""


class SecretTooLarge(Exception):
    """O `lookup` devolveu mais que `MAX_SECRET_BYTES`."""


def child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Ambiente do `secret-tool`: só as variáveis da lista, quando existem."""
    return {name: environ[name] for name in _ALLOWED_ENV if name in environ}


def lookup(
    attributes: Sequence[str],
    *,
    environ: Mapping[str, str],
    timeout: float = LOOKUP_TIMEOUT,
) -> str | None:
    """Segredo sem um `\\n` final, ou `None` só quando a ausência é certa.

    A ausência é o código 0 com stdout vazio, ou o código 1 em silêncio confirmado pela
    sonda. Qualquer outra falha levanta `SecretStoreError`. O stderr serve só para saber se
    está vazio: o conteúdo é descartado.
    """
    code, output, errors = _capture(environ, ["lookup", *attributes], timeout)
    if code == 1 and not output and not errors:
        if is_absent(attributes, environ=environ):
            return None
        raise SecretStoreError("item do cofre bloqueado ou inacessível")
    if code != 0:
        raise SecretStoreError("falha no cofre")
    if output.endswith(b"\n"):
        output = output[:-1]
    if not output:
        return None
    return output.decode("utf-8", "surrogateescape")


def is_absent(attributes: Sequence[str], *, environ: Mapping[str, str]) -> bool:
    """Se a sonda confirma que não há item com os atributos, sem ler nenhum segredo.

    Levanta `SecretStoreError` quando a sonda não consegue responder.
    """
    return _probe_absence(attributes, environ)


def store(
    attributes: Sequence[str],
    label: str,
    secret: str,
    *,
    environ: Mapping[str, str],
    timeout: float = WRITE_TIMEOUT,
) -> None:
    """Grava o segredo exato (o `secret-tool` guardaria um `\\n` final, então não há)."""
    code = _write(environ, ["store", f"--label={label}", *attributes], secret.encode(), timeout)
    if code != 0:
        raise SecretStoreError("o cofre recusou a gravação")


def clear(
    attributes: Sequence[str],
    *,
    environ: Mapping[str, str],
    timeout: float = WRITE_TIMEOUT,
) -> None:
    """Remove as entradas com os atributos; sem entrada, o `secret-tool` falha."""
    code = _write(environ, ["clear", *attributes], None, timeout)
    if code != 0:
        raise SecretStoreError("o cofre recusou a remoção")


def _write(
    environ: Mapping[str, str],
    arguments: list[str],
    stdin: bytes | None,
    timeout: float,
) -> int:
    """Código do `store` ou do `clear`; um stdout acima do limite também é falha do cofre."""
    try:
        code, _ = _run(environ, arguments, stdin, timeout)
    except SecretTooLarge:
        raise SecretStoreError("saída do secret-tool acima do limite") from None
    return code


def _executable(environ: Mapping[str, str]) -> str | None:
    path = environ.get("PATH")
    if not path:
        return None
    return shutil.which("secret-tool", path=path)


def _run(
    environ: Mapping[str, str],
    arguments: list[str],
    stdin: bytes | None,
    timeout: float,
) -> tuple[int, bytes]:
    """Executa o `store` ou o `clear` e devolve o código e o stdout, com o stderr descartado.

    Um stdout maior levanta `SecretTooLarge` sem esperar o fim do processo.
    """
    executable = _executable(environ)
    if executable is None:
        raise SecretStoreUnavailable("secret-tool não encontrado")
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            [executable, *arguments],
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env(environ),
            close_fds=True,
        )
    except OSError:
        raise SecretStoreUnavailable("secret-tool não pôde ser executado") from None
    try:
        if stdin is not None:
            assert process.stdin is not None
            try:
                process.stdin.write(stdin)
                process.stdin.close()
            except BrokenPipeError:
                pass
        output = _read_limited(process, deadline)
        # Acima do limite o filho pode seguir bloqueado no pipe cheio: decide antes do `wait`,
        # e o `finally` o mata.
        if len(output) > MAX_SECRET_BYTES:
            raise SecretTooLarge("segredo acima do limite")
        try:
            code = process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise SecretStoreUnavailable("prazo do secret-tool estourado") from None
        return code, output
    finally:
        # Prazo, limite ou interrupção (inclusive um sinal): o processo não fica vivo.
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout is not None:
            process.stdout.close()


def _read_limited(process: subprocess.Popen, deadline: float) -> bytes:
    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    chunks: list[bytes] = []
    size = 0
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while size <= MAX_SECRET_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SecretStoreUnavailable("prazo do secret-tool estourado")
            if not selector.select(remaining):
                continue
            try:
                chunk = os.read(descriptor, _CHUNK)
            except BlockingIOError:
                continue
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    return b"".join(chunks)


def _capture(
    environ: Mapping[str, str],
    arguments: list[str],
    timeout: float,
) -> tuple[int, bytes, bytes]:
    """Executa o `secret-tool` e devolve o código, o stdout e o stderr.

    Um stdout acima de `MAX_SECRET_BYTES` levanta `SecretTooLarge`, e um stderr acima dele,
    `SecretStoreError`, os dois sem esperar o fim do processo.
    """
    executable = _executable(environ)
    if executable is None:
        raise SecretStoreUnavailable("secret-tool não encontrado")
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            [executable, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env(environ),
            close_fds=True,
        )
    except OSError:
        raise SecretStoreUnavailable("secret-tool não pôde ser executado") from None
    stdout = bytearray()
    stderr = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            for stream, buffer in ((process.stdout, stdout), (process.stderr, stderr)):
                assert stream is not None
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, buffer)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SecretStoreUnavailable("prazo do secret-tool estourado")
                for selected, _ in selector.select(remaining):
                    chunk = os.read(selected.fd, _CHUNK)
                    if not chunk:
                        selector.unregister(selected.fileobj)
                        continue
                    selected.data.extend(chunk)
                    if len(selected.data) > MAX_SECRET_BYTES:
                        if selected.data is stdout:
                            raise SecretTooLarge("segredo acima do limite")
                        raise SecretStoreError("saída de erro do cofre acima do limite")
        try:
            code = process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise SecretStoreUnavailable("prazo do secret-tool estourado") from None
        return code, bytes(stdout), bytes(stderr)
    finally:
        # Prazo, limite ou interrupção (inclusive um sinal): o processo não fica vivo.
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


def lookup_strict(attributes: Sequence[str], *, environ: Mapping[str, str]) -> str | None:
    """Busca distinguindo ausência de falha, sem divulgar a saída de erro do cofre."""
    try:
        code, stdout, stderr = _capture(environ, ["lookup", *attributes], LOOKUP_TIMEOUT)
    except SecretTooLarge:
        raise SecretStoreError("saída do cofre acima do limite") from None
    if code == 1 and not stdout and not stderr:
        if _probe_absence(attributes, environ):
            return None
        raise SecretStoreError("item do cofre bloqueado ou inacessível")
    if code != 0 or stderr or not stdout:
        raise SecretStoreError("falha no cofre")
    if stdout.endswith(b"\n"):
        stdout = stdout[:-1]
    try:
        return stdout.decode("ascii")
    except UnicodeDecodeError:
        raise SecretStoreError("valor inválido no cofre") from None


def _probe_absence(attributes: Sequence[str], environ: Mapping[str, str]) -> bool:
    """Confirma ausência de itens, inclusive bloqueados, sem consultar seu conteúdo."""
    import sys

    try:
        result = subprocess.run(
            [sys.executable, "-P", "-m", "metreo.secret_store", "probe", *attributes],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env(environ),
            close_fds=True,
            timeout=LOOKUP_TIMEOUT,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        raise SecretStoreUnavailable("não foi possível verificar o cofre") from None
    if result.returncode != 0 or result.stdout not in (b"absent\n", b"present\n"):
        raise SecretStoreError("não foi possível verificar o cofre")
    return result.stdout == b"absent\n"


def _probe_worker(attributes: Sequence[str]) -> int:
    """Executa SearchItems pela libsecret em processo limitado pelo chamador."""
    import ctypes
    import sys

    if len(attributes) == 0 or len(attributes) % 2:
        return 2
    try:
        glib = ctypes.CDLL("libglib-2.0.so.0")
        gobject = ctypes.CDLL("libgobject-2.0.so.0")
        secret = ctypes.CDLL("libsecret-1.so.0")
        pointer = ctypes.c_void_p
        chars = ctypes.POINTER(ctypes.c_char_p)
        glib.g_hash_table_new.argtypes = [pointer, pointer]
        glib.g_hash_table_new.restype = pointer
        glib.g_hash_table_insert.argtypes = [pointer, pointer, pointer]
        glib.g_hash_table_unref.argtypes = [pointer]
        glib.g_strfreev.argtypes = [chars]
        glib.g_error_free.argtypes = [pointer]
        gobject.g_object_unref.argtypes = [pointer]
        secret.secret_service_get_sync.argtypes = [ctypes.c_int, pointer, ctypes.POINTER(pointer)]
        secret.secret_service_get_sync.restype = pointer
        secret.secret_service_search_for_dbus_paths_sync.argtypes = [
            pointer,
            pointer,
            pointer,
            pointer,
            ctypes.POINTER(chars),
            ctypes.POINTER(chars),
            ctypes.POINTER(pointer),
        ]
        secret.secret_service_search_for_dbus_paths_sync.restype = ctypes.c_int
        entries = [ctypes.create_string_buffer(value.encode("utf-8")) for value in attributes]
        table = glib.g_hash_table_new(
            ctypes.cast(glib.g_str_hash, pointer), ctypes.cast(glib.g_str_equal, pointer)
        )
        if not table:
            return 2
        error = pointer()
        service = None
        unlocked, locked = chars(), chars()
        try:
            for index in range(0, len(entries), 2):
                glib.g_hash_table_insert(
                    table,
                    ctypes.cast(entries[index], pointer),
                    ctypes.cast(entries[index + 1], pointer),
                )
            service = secret.secret_service_get_sync(0, None, ctypes.byref(error))
            if not service or error.value:
                return 2
            ok = secret.secret_service_search_for_dbus_paths_sync(
                service,
                None,
                table,
                None,
                ctypes.byref(unlocked),
                ctypes.byref(locked),
                ctypes.byref(error),
            )
            if not ok or error.value:
                return 2
            present = bool((unlocked and unlocked[0]) or (locked and locked[0]))
            sys.stdout.write("present\n" if present else "absent\n")
            return 0
        finally:
            if unlocked:
                glib.g_strfreev(unlocked)
            if locked:
                glib.g_strfreev(locked)
            if error.value:
                glib.g_error_free(error)
            if service:
                gobject.g_object_unref(service)
            glib.g_hash_table_unref(table)
    except OSError, AttributeError, ValueError:
        return 2


if __name__ == "__main__":
    import sys

    raise SystemExit(
        _probe_worker(sys.argv[2:]) if len(sys.argv) > 1 and sys.argv[1] == "probe" else 2
    )
