"""GTK 3, AyatanaAppIndicator3 e D-Bus. É o único módulo do METREO que importa `gi`."""

import signal
from collections.abc import Callable

from .menu import Action, Item, Model

APP_ID = "metreo-indicator"
BUS_NAME = "org.metreo.Indicator"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
_DO_NOT_QUEUE = 4
_PRIMARY_OWNER = 1


class Unavailable(Exception):
    """O indicador não pode rodar aqui; `packages` diz se falta pacote do sistema."""

    def __init__(self, cause: str, *, packages: bool = False) -> None:
        super().__init__(cause)
        self.cause = cause
        self.packages = packages


class AlreadyRunning(Exception):
    """Já há um indicador na sessão."""


def load() -> GtkBackend:
    """Importa o `gi`, confere a sessão gráfica e reserva a instância única."""
    try:
        import gi
    except ImportError:
        raise Unavailable("o módulo `gi` (PyGObject) não está instalado", packages=True) from None
    try:
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
    except ImportError, ValueError:
        raise Unavailable("o GTK 3 não está instalado", packages=True) from None
    try:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3
    except ImportError, ValueError:
        raise Unavailable("o AyatanaAppIndicator3 não está instalado", packages=True) from None
    if Gdk.Display.get_default() is None:
        raise Unavailable("não há sessão gráfica")
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        # O nome some com o processo: não há arquivo de trava no estado.
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "RequestName",
            GLib.Variant("(su)", (BUS_NAME, _DO_NOT_QUEUE)),
            GLib.VariantType("(u)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
    except GLib.Error:
        raise Unavailable("não há sessão gráfica (sem D-Bus da sessão)") from None
    if reply.unpack()[0] != _PRIMARY_OWNER:
        raise AlreadyRunning
    return GtkBackend(Gtk, GLib, Gio, AyatanaAppIndicator3, bus)


class GtkBackend:
    def __init__(self, gtk, glib, gio, appindicator, bus) -> None:
        self._gtk = gtk
        self._glib = glib
        self._gio = gio
        self._appindicator = appindicator
        self._bus = bus
        self._indicator = None
        self._widgets = {}

    def create(self, model: Model, on_action: Callable[[Action], None]) -> None:
        library = self._appindicator
        self._indicator = library.Indicator.new(
            APP_ID, model.icon, library.IndicatorCategory.APPLICATION_STATUS
        )
        self._indicator.set_status(library.IndicatorStatus.ACTIVE)
        self._indicator.set_title("METREO")
        root = self._gtk.Menu()
        self._fill(root, model.items, on_action)
        root.show()
        self._indicator.set_menu(root)
        self.set_label(model.label)
        self.set_icon(model.icon, model.description)

    def _fill(self, parent, items: tuple[Item, ...], on_action) -> None:
        for item in items:
            # Os informativos ficam habilitados: o teclado pula os desabilitados.
            widget = self._gtk.MenuItem.new_with_label(item.text)
            widget.set_use_underline(False)
            if item.submenu:
                child = self._gtk.Menu()
                self._fill(child, item.submenu, on_action)
                child.show()
                widget.set_submenu(child)
            if item.action is not None:
                widget.connect("activate", lambda _, action=item.action: on_action(action))
            parent.append(widget)
            self._widgets[item.key] = widget
            self.set_visible(item.key, item.visible)

    def set_label(self, text: str) -> None:
        self._indicator.set_label(text, text)

    def set_icon(self, name: str, description: str) -> None:
        self._indicator.set_icon_full(name, description)

    def set_text(self, key: str, text: str) -> None:
        self._widgets[key].set_label(text)

    def set_visible(self, key: str, visible: bool) -> None:
        self._widgets[key].set_visible(visible)

    def every(self, seconds: int, callback: Callable[[], None]) -> None:
        def tick() -> bool:
            callback()
            return self._glib.SOURCE_CONTINUE

        self._glib.timeout_add_seconds(seconds, tick)

    def call_soon(self, callback: Callable[[], None]) -> None:
        def once() -> bool:
            callback()
            return self._glib.SOURCE_REMOVE

        self._glib.idle_add(once)

    def watch_panel(self, callback: Callable[[bool], None]) -> None:
        # Sem o serviço, o "sumiu" é chamado já no começo.
        self._gio.bus_watch_name_on_connection(
            self._bus,
            WATCHER_NAME,
            self._gio.BusNameWatcherFlags.NONE,
            lambda *_: callback(True),
            lambda *_: callback(False),
        )

    def run(self) -> None:
        def stop() -> bool:
            self.quit()
            return self._glib.SOURCE_REMOVE

        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self._glib.unix_signal_add(self._glib.PRIORITY_HIGH, number, stop)
        self._gtk.main()

    def quit(self) -> None:
        self._gtk.main_quit()
