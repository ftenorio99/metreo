"""Coletas da TUI, cada uma num subprocesso `metreo <harness> collect` ou `metreo health collect`.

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
        self._health: subprocess.Popen | None = None
        self._deadline: float | None = None

    @property
    def running(self) -> frozenset[Harness]:
        return frozenset(self._running)

    def start_all(self) -> None:
        """Inicia a coleta de cada harness que ainda não tem uma, sem `--force`."""
        for harness, command in COMMANDS.items():
            if harness in self._running or self._deadline is not None:
                continue
            self._running[harness] = self._start(command, keeps_key=harness is Harness.OPENCODE_GO)

    def start_health(self) -> None:
        """Inicia a consulta da saúde dos provedores, se não há uma, sem `--force`."""
        if self._health is not None or self._deadline is not None:
            return
        try:
            self._health = self._start("health", keeps_key=False)
        except OSError:
            # A saúde é complementar: sem o processo, o painel segue e o estado vence.
            self._health = None

    def _start(self, command: str, *, keeps_key: bool) -> subprocess.Popen:
        env = dict(self._environ)
        if not keeps_key:
            env.pop(ENV_VAR, None)
        return self._spawn(
            [sys.executable, "-I", "-m", "metreo", command, "collect"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Fora do grupo do terminal: cada coletor recebe só o `SIGTERM` da TUI.
            start_new_session=True,
        )

    def reap_health(self) -> bool:
        """Retira a consulta de saúde terminada; diz se havia uma."""
        if self._health is None or self._health.poll() is None:
            return False
        self._health = None
        return True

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
        if self._health is not None:
            self._health.terminate()

    @property
    def expired(self) -> bool:
        """O prazo dado por `terminate` acabou."""
        return self._deadline is not None and self._monotonic() >= self._deadline

    @property
    def settled(self) -> bool:
        """Depois de `terminate`: não há mais o que esperar."""
        self.reap()
        self.reap_health()
        return (not self._running and self._health is None) or self.expired

    def wait(self) -> None:
        """Encerra e espera, no total, até o prazo de `terminate`."""
        self.terminate()
        while not self.settled:
            time.sleep(0.05)
