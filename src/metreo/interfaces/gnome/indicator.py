"""Ciclo de leitura, diferença entre modelos e ações do indicador, sem GTK (issue #67)."""

import sys
import threading
from collections.abc import Callable, Iterator
from typing import Protocol

from . import menu
from .collection import ClaudeCollection
from .menu import Action, Item, Model
from .state import Plan, Reading, StateReader

CYCLE_SECONDS = 30
COLLECT_SECONDS = 120
NO_PANEL = (
    "metreo: o painel não aceita indicadores (sem org.kde.StatusNotifierWatcher); ative a "
    "extensão ubuntu-appindicators ou use `metreo tui` ou `metreo status`"
)

# Recebe o alvo (`tui` ou `status`) e o que chamar se a abertura falhar depois; devolve se abriu.
OpenTerminal = Callable[[str, Callable[[], None]], bool]


class Backend(Protocol):
    def create(self, model: Model, on_action: Callable[[Action], None]) -> None: ...
    def set_label(self, text: str) -> None: ...
    def set_icon(self, name: str, description: str) -> None: ...
    def set_text(self, key: str, text: str) -> None: ...
    def set_visible(self, key: str, visible: bool) -> None: ...
    def every(self, seconds: int, callback: Callable[[], None]) -> None: ...
    def watch_panel(self, callback: Callable[[bool], None]) -> None: ...
    def call_soon(self, callback: Callable[[], None]) -> None:
        """Pode ser chamado de outra thread: roda `callback` no laço da interface."""

    def quit(self) -> None: ...


def _spawn(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True).start()


def _walk(items: tuple[Item, ...]) -> Iterator[Item]:
    for item in items:
        yield item
        yield from _walk(item.submenu)


def _warn(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


class Indicator:
    """Tudo aqui roda no laço da interface.

    Só a leitura do estado e a espera pela consulta do Claude vão para outra thread.
    """

    def __init__(
        self,
        backend: Backend,
        reader: StateReader,
        open_terminal: OpenTerminal,
        *,
        spawn: Callable[[Callable[[], None]], None] = _spawn,
        warn: Callable[[str], None] = _warn,
        collection: ClaudeCollection | None = None,
    ) -> None:
        self._backend = backend
        self._reader = reader
        self._open_terminal = open_terminal
        self._spawn = spawn
        self._warn = warn
        self._collection = collection
        self._reread_pending = False
        self._reading: Reading | None = None
        self._model = menu.build(None)
        self._running: Plan | None = None
        self._retry_pending = False
        self._internal_error = False
        self._terminal_error = False
        self._warned = False

    def start(self) -> None:
        self._backend.create(self._model, self.activate)
        self._backend.watch_panel(self.panel_changed)
        self._backend.every(CYCLE_SECONDS, self.cycle)
        self.cycle()
        if self._collection is not None:
            self._backend.every(COLLECT_SECONDS, self.collect)
            self.collect()

    def collect(self) -> None:
        """Dispara a consulta do Claude e relê o estado quando ela termina."""
        try:
            child = self._collection.start()
            if child is not None:
                self._spawn(lambda: self._await(child))
        except Exception:
            self._internal_error = True
            self._render()

    def cycle(self, *, force: bool = False) -> None:
        """Começa uma leitura; com outra em andamento, o ciclo é ignorado."""
        if self._running is not None:
            return
        try:
            plan = self._reader.plan(force=force)
            self._running = plan
            self._spawn(lambda: self._read(plan))
        except Exception:
            self._running = None
            self._internal_error = True
            self._render()

    def _await(self, child) -> None:
        child.wait()
        self._backend.call_soon(self._collected)

    def _collected(self) -> None:
        # Com uma leitura em andamento, ela pode ser de antes da gravação: lê de novo depois.
        if self._running is None:
            self.cycle()
        else:
            self._reread_pending = True

    def activate(self, action: Action) -> None:
        if action is Action.QUIT:
            self._backend.quit()
        elif action is Action.RETRY:
            self._retry()
        else:
            opened = self._open_terminal(action.value, self._terminal_failed_later)
            self._terminal_error = not opened
            self._render()

    def panel_changed(self, present: bool) -> None:
        """Um aviso por queda do serviço do painel."""
        if present:
            self._warned = False
        elif not self._warned:
            self._warned = True
            self._warn(NO_PANEL)

    def _retry(self) -> None:
        if self._running is None:
            self.cycle(force=True)
        elif not self._running.consults_vault:
            self._retry_pending = True

    def _read(self, plan: Plan) -> None:
        try:
            reading = self._reader.read(plan)
        except Exception:
            # Sem o texto da exceção: ele pode citar o conteúdo do estado.
            reading = None
        self._backend.call_soon(lambda: self._finish(reading))

    def _finish(self, reading: Reading | None) -> None:
        self._running = None
        try:
            if reading is None:
                raise ValueError
            menu.build(reading)
        except Exception:
            self._internal_error = True
        else:
            self._reading, self._internal_error = reading, False
        self._render()
        retry, reread = self._retry_pending, self._reread_pending
        self._retry_pending = self._reread_pending = False
        if retry or reread:
            self.cycle(force=retry)

    def _terminal_failed_later(self) -> None:
        def show() -> None:
            self._terminal_error = True
            self._render()

        self._backend.call_soon(show)

    def _render(self) -> None:
        model = menu.build(
            self._reading,
            internal_error=self._internal_error,
            terminal_error=self._terminal_error,
        )
        self._apply(model)

    def _apply(self, model: Model) -> None:
        """Manda ao backend só o que mudou."""
        old, self._model = self._model, model
        if model.label != old.label:
            self._backend.set_label(model.label)
        if (model.icon, model.description) != (old.icon, old.description):
            self._backend.set_icon(model.icon, model.description)
        for before, after in zip(_walk(old.items), _walk(model.items), strict=True):
            # Um item oculto guarda o texto antigo no widget, mas o modelo dele é vazio.
            if after.visible and after.text != before.text:
                self._backend.set_text(after.key, after.text)
            if after.visible != before.visible:
                self._backend.set_visible(after.key, after.visible)
