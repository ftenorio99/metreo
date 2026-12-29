"""A consulta do Claude que o indicador dispara: `metreo claude collect` (issue #86).

O indicador roda no Python do sistema; a consulta roda no Python do METREO, recebido em
`--python`, numa sessão própria.
"""

import os
import subprocess
from collections.abc import Callable, Mapping

from metreo.collectors.opencode_go import ENV_VAR

SHUTDOWN_SECONDS = 6.0


class ClaudeCollection:
    """No máximo uma consulta em andamento."""

    def __init__(
        self,
        python: str,
        spawn: Callable[..., subprocess.Popen] = subprocess.Popen,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._python = python
        self._spawn = spawn
        self._environ = os.environ if environ is None else environ
        self._child: subprocess.Popen | None = None
        self._closed = False

    def start(self) -> subprocess.Popen | None:
        """O processo novo, que quem chama espera; `None` se não começou."""
        if self._closed or (self._child is not None and self._child.poll() is None):
            return None
        env = dict(self._environ)
        env.pop(ENV_VAR, None)
        try:
            self._child = self._spawn(
                [self._python, "-I", "-m", "metreo", "claude", "collect"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return None
        return self._child

    def close(self) -> None:
        """`SIGTERM` e espera até `SHUTDOWN_SECONDS`; a consulta encerra o `claude` dela."""
        self._closed = True
        if self._child is None or self._child.poll() is not None:
            return
        self._child.terminate()
        try:
            self._child.wait(SHUTDOWN_SECONDS)
        except subprocess.TimeoutExpired:
            pass
