"""Leituras, backend e laço falsos dos testes do indicador (issue #67)."""

from datetime import UTC, datetime

from metreo.interfaces.gnome.indicator import Indicator
from metreo.interfaces.gnome.menu import Model
from metreo.interfaces.gnome.state import AlertsReading, Reading
from test_status_cli import healths, reads

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def reading(*, alerts=None, health=None, at=NOW, **snapshots) -> Reading:
    """Os harnesses não citados ficam sem snapshot."""
    return Reading(at, reads(**snapshots), health or healths(), alerts or AlertsReading())


def walk(items):
    for item in items:
        yield item
        yield from walk(item.submenu)


def texts(model: Model) -> dict[str, str]:
    """Chave -> texto dos itens visíveis, na ordem do menu."""
    return {item.key: item.text for item in walk(model.items) if item.visible}


class FakeBackend:
    """Guarda o que o painel mostraria e cada chamada recebida."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.queue: list = []
        self.timers: dict = {}
        self.stopped = False

    def create(self, model, on_action) -> None:
        self.on_action = on_action
        self.label, self.icon = model.label, (model.icon, model.description)
        self.items = {item.key: [item.text, item.visible] for item in walk(model.items)}

    def set_label(self, text) -> None:
        self.calls.append(("label", text))
        self.label = text

    def set_icon(self, name, description) -> None:
        self.calls.append(("icon", name, description))
        self.icon = (name, description)

    def set_text(self, key, text) -> None:
        self.calls.append(("text", key, text))
        self.items[key][0] = text

    def set_visible(self, key, visible) -> None:
        self.calls.append(("visible", key, visible))
        self.items[key][1] = visible

    def every(self, seconds, callback) -> None:
        self.timers[seconds] = callback
        self.period, self.timer = next(iter(self.timers.items()))

    def watch_panel(self, callback) -> None:
        self.panel = callback

    def call_soon(self, callback) -> None:
        self.queue.append(callback)

    def quit(self) -> None:
        self.stopped = True

    def shown(self) -> dict[str, str]:
        return {key: text for key, (text, visible) in self.items.items() if visible}


class Loop:
    """Um indicador com as leituras paradas até `finish`."""

    def __init__(
        self, reader, open_terminal=lambda target, on_failure: True, collection=None
    ) -> None:
        self.backend = FakeBackend()
        self.threads: list = []
        self.warnings: list[str] = []
        self.indicator = Indicator(
            self.backend,
            reader,
            open_terminal,
            spawn=self.threads.append,
            warn=self.warnings.append,
            collection=collection,
        )
        self.indicator.start()

    def finish(self) -> None:
        """Roda as leituras pendentes e entrega o resultado ao laço."""
        while self.threads or self.backend.queue:
            if self.threads:
                self.threads.pop(0)()
            while self.backend.queue:
                self.backend.queue.pop(0)()
