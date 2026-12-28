"""Subprocessos da TUI: as coletas e a chave do OpenCode Go (`metreo opencode-go key`).

Os subprocessos reaproveitam a trava, o intervalo mínimo, os sinais e a limpeza dos comandos
da CLI. A saída das coletas é descartada. A chave guardada não entra na memória da TUI; a
digitada na tela de configurações só passa por ela até o stdin do `key set`.
"""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from metreo.collectors.opencode_go import ENV_VAR
from metreo.core.snapshot import Harness

# O Claude Code é passivo: quem grava a leitura dele é a statusline.
COMMANDS = {
    Harness.CODEX_CLI: "codex",
    Harness.ANTIGRAVITY: "antigravity",
    Harness.OPENCODE_GO: "opencode-go",
}
SHUTDOWN_SECONDS = 6.0


@dataclass(frozen=True)
class KeyResult:
    """Um `metreo opencode-go key <action>` que terminou."""

    action: str
    code: int
    stdout: str
    stderr: str
    cancelled: bool


def _output(stream) -> str:
    """O que o processo terminado deixou no pipe, sem esperar por quem ainda o tenha aberto."""
    if stream is None:
        return ""
    with stream:
        os.set_blocking(stream.fileno(), False)
        return (stream.read() or b"").decode(errors="replace")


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
        self._key: tuple[str, subprocess.Popen] | None = None
        self._key_cancelled = False
        # Consultas da chave canceladas que ainda não terminaram.
        self._retired: list[subprocess.Popen] = []

    @property
    def variable_defined(self) -> bool:
        """A variável da chave está definida e não vazia, e prevalece sobre o cofre."""
        return bool(self._environ.get(ENV_VAR))

    @property
    def key_action(self) -> str | None:
        """`status`, `set` ou `clear` em andamento ou ainda não recolhido."""
        return None if self._key is None else self._key[0]

    def start_key(self, action: str, key: str | None = None) -> bool:
        """Inicia `key <action>`; a chave vai só pelo stdin, fechado logo depois.

        No máximo um por vez: uma consulta em andamento é cancelada, mas uma gravação ou
        remoção recusa o pedido.
        """
        if self._deadline is not None:
            return False
        if self._key is not None:
            if self._key[0] != "status":
                return False
            self.cancel_key()
            self._retired.append(self._key[1])
            self._key = None
        try:
            child = self._spawn(
                [sys.executable, "-I", "-m", "metreo", "opencode-go", "key", action],
                env=dict(self._environ),
                stdin=subprocess.DEVNULL if key is None else subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            return False
        self._key = (action, child)
        self._key_cancelled = False
        if key is not None:
            try:
                with child.stdin as stdin:
                    stdin.write(key.encode())
            except OSError:
                pass  # o processo já saiu: o código dele diz o resultado
        return True

    def cancel_key(self) -> None:
        """Um único `SIGINT`: o cofre mata o `secret-tool`. `SIGTERM` o deixaria órfão."""
        if self._key is None or self._key_cancelled:
            return
        self._key_cancelled = True
        self._key[1].send_signal(signal.SIGINT)

    def reap_key(self) -> KeyResult | None:
        """Retira e devolve o processo de chave terminado, se há um."""
        for child in [child for child in self._retired if child.poll() is not None]:
            self._retired.remove(child)
            _output(child.stdout)
            _output(child.stderr)
        if self._key is None:
            return None
        action, child = self._key
        code = child.poll()
        if code is None:
            return None
        self._key = None
        stdout, stderr = _output(child.stdout), _output(child.stderr)
        return KeyResult(action, code, stdout, stderr, self._key_cancelled)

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
        self.cancel_key()

    @property
    def expired(self) -> bool:
        """O prazo dado por `terminate` acabou."""
        return self._deadline is not None and self._monotonic() >= self._deadline

    @property
    def settled(self) -> bool:
        """Depois de `terminate`: não há mais o que esperar."""
        self.reap()
        self.reap_health()
        self.reap_key()
        idle = not (self._running or self._retired) and self._health is None and self._key is None
        return idle or self.expired

    def wait(self) -> None:
        """Encerra e espera, no total, até o prazo de `terminate`."""
        self.terminate()
        while not self.settled:
            time.sleep(0.05)
