"""Coletas da TUI, cada uma num subprocesso `metreo <harness> collect`.

O subprocesso reaproveita a trava, o intervalo mínimo, os sinais e a limpeza dos comandos da
CLI, e a chave do OpenCode Go não passa pela TUI. A saída dele é descartada.
"""

import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping

from metreo.collectors.opencode_go import ENV_VAR
from metreo.core.snapshot import Harness

# O Claude Code é passivo: quem grava a leitura dele é a statusline.
COMMANDS = {
    Harness.CODEX_CLI: "codex",
    Harness.ANTIGRAVITY: "antigravity",
    Harness.OPENCODE_GO: "opencode-go",
}
SHUTDOWN_SECONDS = 6.0


class Collections:
    """No máximo uma coleta em andamento por harness."""

    def __init__(
        self,
        spawn: Callable[..., subprocess.Popen] = subprocess.Popen,
        environ: Mapping[str, str] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._spawn = spawn
        self._environ = os.environ if environ is None else environ
        self._monotonic = monotonic
        self._running: dict[Harness, subprocess.Popen] = {}
        self._deadline: float | None = None

    @property
    def running(self) -> frozenset[Harness]:
        return frozenset(self._running)

    def start_all(self) -> None:
        """Inicia a coleta de cada harness que ainda não tem uma, sem `--force`."""
        for harness, command in COMMANDS.items():
            if harness in self._running or self._deadline is not None:
                continue
            env = dict(self._environ)
            if harness is not Harness.OPENCODE_GO:
                env.pop(ENV_VAR, None)
            self._running[harness] = self._spawn(
                [sys.executable, "-I", "-m", "metreo", command, "collect"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # Fora do grupo do terminal: cada coletor recebe só o `SIGTERM` da TUI.
                start_new_session=True,
            )

    def reap(self) -> list[Harness]:
        """Retira e devolve as coletas que terminaram."""
        done = [harness for harness, child in self._running.items() if child.poll() is not None]
        for harness in done:
            del self._running[harness]
        return done

    def terminate(self) -> None:
        """`SIGTERM` uma vez em cada coleta. Nunca `SIGKILL`, que deixaria o harness órfão."""
        if self._deadline is not None:
            return
        self._deadline = self._monotonic() + SHUTDOWN_SECONDS
        for child in self._running.values():
            child.terminate()

    @property
    def settled(self) -> bool:
        """Depois de `terminate`: não há mais o que esperar."""
        self.reap()
        expired = self._deadline is not None and self._monotonic() >= self._deadline
        return not self._running or expired

    def wait(self) -> None:
        """Encerra e espera, no total, até o prazo de `terminate`."""
        self.terminate()
        while not self.settled:
            time.sleep(0.05)
