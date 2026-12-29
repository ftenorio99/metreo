"""Laço comum das consultas por linhas JSON a um processo de grupo próprio (SPEC-6, issue #86).

Escreve sem bloquear, lê linha a linha com limites de tamanho e de total, respeita o prazo e
o sinal registrado por quem chama. Cada consulta define o protocolo, as falhas e o
encerramento.
"""

import json
import os
import selectors
import signal
import subprocess
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from metreo.core.snapshot import FailureReason

_READ_CHUNK = 65_536


class Cancellation(Protocol):
    """Sinal registrado por quem chama, com um descritor que acorda o laço."""

    def fileno(self) -> int: ...

    def requested(self) -> int | None: ...


def encode_message(message: Mapping[str, Any]) -> bytes:
    """Uma linha JSON compacta; `surrogatepass` evita falha com um `id` de texto inválido."""
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    return text.encode("utf-8", "surrogatepass") + b"\n"


class LineSession:
    """Uma consulta a um processo já iniciado; `_handle` diz quando a resposta chegou."""

    max_line: int
    max_total: int
    max_replies: int

    def __init__(
        self,
        process: subprocess.Popen,
        deadline: float,
        monotonic: Callable[[], float],
        cancel: Cancellation | None,
    ) -> None:
        self.process = process
        self.deadline = deadline
        self.monotonic = monotonic
        self.cancel = cancel
        self.stdin = process.stdin.fileno()
        self.stdout = process.stdout.fileno()
        self.pidfd = os.pidfd_open(process.pid)
        self.selector = selectors.DefaultSelector()
        self.pending = bytearray()  # fila de saída
        self.writing = False
        self.replies = 0
        self.buffer = bytearray()
        self.total = 0
        self.received: Any = None

    # -- o que cada consulta define ----------------------------------------------------

    def _start(self) -> None:
        """Enfileira a primeira mensagem."""
        raise NotImplementedError

    def _handle(self, line: bytes) -> bool:
        """Trata uma linha; verdadeiro quando `received` está pronto."""
        raise NotImplementedError

    def _failure(self, reason: FailureReason) -> Exception:
        raise NotImplementedError

    def _interrupted(self, signum: int) -> Exception:
        raise NotImplementedError

    def _ended(self) -> Exception:
        """O processo terminou, fechou o stdout ou o stdin quebrou antes da resposta."""
        return self._failure(FailureReason.PROCESS_ERROR)

    # -- laço --------------------------------------------------------------------------

    def run(self) -> Any:
        self._check_cancel()
        os.set_blocking(self.stdin, False)
        os.set_blocking(self.stdout, False)
        self.selector.register(self.stdout, selectors.EVENT_READ, "out")
        self.selector.register(self.pidfd, selectors.EVENT_READ, "exit")
        if self.cancel is not None:
            self.selector.register(self.cancel.fileno(), selectors.EVENT_READ, "cancel")
        self._start()
        while True:
            self._check_cancel()
            remaining = self.deadline - self.monotonic()
            if remaining <= 0:
                raise self._failure(FailureReason.TIMEOUT)
            self._update_write_interest()
            events = self.selector.select(remaining)
            # A saída vem antes do fim do processo: o que ele escreveu antes de sair vale.
            for key, _ in sorted(events, key=lambda event: event[0].data != "out"):
                if key.data == "cancel":
                    drain(key.fd)
                elif key.data == "in":
                    self._write()
                elif key.data == "out":
                    if self._read():
                        return self.received
                elif key.data == "exit":
                    if self._read_rest():
                        return self.received
                    raise self._ended()

    def _check_cancel(self) -> None:
        if self.cancel is not None:
            signum = self.cancel.requested()
            if signum is not None:
                raise self._interrupted(signum)

    # -- escrita -----------------------------------------------------------------------

    def _send(self, message: Mapping[str, Any]) -> None:
        self.pending += encode_message(message)

    def _queue_reply(self, reply: bytes) -> None:
        self.replies += len(reply)
        if self.replies > self.max_replies:
            raise self._failure(FailureReason.INVALID_RESPONSE)
        self.pending += reply

    def _update_write_interest(self) -> None:
        if self.pending and not self.writing:
            self.selector.register(self.stdin, selectors.EVENT_WRITE, "in")
            self.writing = True
        elif not self.pending and self.writing:
            self.selector.unregister(self.stdin)
            self.writing = False

    def _write(self) -> None:
        try:
            written = os.write(self.stdin, self.pending)
        except BlockingIOError:
            return
        except BrokenPipeError:
            raise self._ended() from None
        del self.pending[:written]

    # -- leitura -----------------------------------------------------------------------

    def _read(self) -> bool:
        """Lê o que houver; devolve verdadeiro com a resposta recebida."""
        try:
            chunk = os.read(self.stdout, _READ_CHUNK)
        except BlockingIOError:
            return False
        if not chunk:
            if self._feed_final():
                return True
            raise self._ended()
        return self._feed(chunk)

    def _read_rest(self) -> bool:
        """Depois que o líder saiu, consome o que ficou no pipe."""
        while True:
            try:
                chunk = os.read(self.stdout, _READ_CHUNK)
            except BlockingIOError:
                return False
            if not chunk:
                return self._feed_final()
            if self._feed(chunk):
                return True

    def _feed(self, chunk: bytes) -> bool:
        self.buffer += chunk
        while True:
            end = self.buffer.find(b"\n")
            if end == -1:
                if (
                    len(self.buffer) > self.max_line
                    or self.total + len(self.buffer) > self.max_total
                ):
                    raise self._failure(FailureReason.INVALID_RESPONSE)
                return False
            if end > self.max_line or self.total + end + 1 > self.max_total:
                raise self._failure(FailureReason.INVALID_RESPONSE)
            line = bytes(self.buffer[:end])
            del self.buffer[: end + 1]
            self.total += end + 1
            if self._handle(line):
                return True  # bytes depois da resposta não contam

    def _feed_final(self) -> bool:
        """Linha final sem `\\n` antes do fim do stdout."""
        if not self.buffer:
            return False
        line = bytes(self.buffer)
        self.buffer.clear()
        if len(line) > self.max_line or self.total + len(line) > self.max_total:
            raise self._failure(FailureReason.INVALID_RESPONSE)
        self.total += len(line)
        return self._handle(line)


def signal_group(pid: int, signum: int) -> None:
    try:
        os.killpg(pid, signum)
    except ProcessLookupError:
        pass


def wait_exit(pidfd: int, pid: int, seconds: float) -> int | None:
    """Espera a saída do líder sem recolhê-lo; devolve o código, ou `None`."""
    with selectors.DefaultSelector() as selector:
        selector.register(pidfd, selectors.EVENT_READ)
        if not selector.select(seconds):
            return None
    info = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
    if info is None or info.si_code != os.CLD_EXITED:
        return None
    return info.si_status


def end_group(process: subprocess.Popen, pidfd: int, grace: float) -> None:
    """`SIGTERM` ao grupo, espera sem recolher, `SIGKILL`, recolhe e fecha os descritores."""
    signal_group(process.pid, signal.SIGTERM)
    wait_exit(pidfd, process.pid, grace)
    signal_group(process.pid, signal.SIGKILL)
    process.wait()
    process.stdout.close()
    os.close(pidfd)


def discard_process(process: subprocess.Popen) -> None:
    """Nem o descritor do processo foi aberto: só resta o `SIGKILL`."""
    signal_group(process.pid, signal.SIGKILL)
    process.wait()
    process.stdin.close()
    process.stdout.close()


def drain(descriptor: int) -> None:
    try:
        while os.read(descriptor, 512):
            pass
    except BlockingIOError:
        pass
