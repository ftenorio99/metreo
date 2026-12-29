"""Sinais durante uma consulta a um processo de grupo próprio (`codex` e `claude collect`)."""

import os
import signal

_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class Interrupt(BaseException):
    """Sinal recebido sem consulta em execução. `BaseException` para não virar falha."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


class Signals:
    """Handlers de `SIGTERM`, `SIGINT` e `SIGHUP` do início da coleta ao fim da consulta.

    Fora da consulta o handler interrompe na hora. Durante a consulta (`deferred`) ele só
    registra o primeiro sinal e acorda o laço pelo `set_wakeup_fd`, sem levantar exceção.
    """

    def __init__(self) -> None:
        self.deferred = False
        self.pending: int | None = None
        self._read = self._write = -1

    def install(self) -> None:
        self._read, self._write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        signal.set_wakeup_fd(self._write, warn_on_full_buffer=False)
        for signum in _SIGNALS:
            signal.signal(signum, self._handle)

    def _handle(self, signum: int, _frame: object) -> None:
        if not self.deferred:
            raise Interrupt(signum)
        if self.pending is None:
            self.pending = signum

    def fileno(self) -> int:
        return self._read

    def requested(self) -> int | None:
        return self.pending

    def restore(self) -> None:
        """Volta os três sinais ao padrão do sistema (`SIG_DFL`)."""
        if self._read == -1:
            return
        for signum in _SIGNALS:
            signal.signal(signum, signal.SIG_DFL)
        signal.set_wakeup_fd(-1)
        os.close(self._read)
        os.close(self._write)
        self._read = self._write = -1
