"""Auxiliar que fala com `org.freedesktop.Notifications`.

Programa independente, que não importa o METREO: roda por caminho com `/usr/bin/python3 -I`
(ADR 0008). `check` confere o serviço; `send` lê do stdin uma lista JSON de `{"title", "body"}`.
O resultado sai só pelo código de saída, e nada é escrito.
"""

import json
import sys

_NAME = "org.freedesktop.Notifications"
_PATH = "/org/freedesktop/Notifications"
_APP_NAME = "METREO"
_NORMAL_URGENCY = 1
# Só para o auxiliar não ficar preso se quem o chamou morrer: o prazo é de quem chama.
_CALL_MILLISECONDS = 5000


def _run(action: str) -> None:
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def call(method, parameters, reply):
        bus.call_sync(
            _NAME,
            _PATH,
            _NAME,
            method,
            parameters,
            GLib.VariantType(reply),
            Gio.DBusCallFlags.NONE,
            _CALL_MILLISECONDS,
            None,
        )

    if action == "check":
        call("GetServerInformation", None, "(ssss)")
        return
    for message in json.loads(sys.stdin.buffer.read()):
        # Sem ícone, ação nem `desktop-entry`; `replaces_id` 0 e o prazo padrão do servidor.
        parameters = GLib.Variant(
            "(susssasa{sv}i)",
            (
                _APP_NAME,
                0,
                "",
                message["title"],
                message["body"],
                [],
                {"urgency": GLib.Variant("y", _NORMAL_URGENCY)},
                -1,
            ),
        )
        call("Notify", parameters, "(u)")


def main(argv: list[str]) -> int:
    if argv not in (["check"], ["send"]):
        return 2
    try:
        _run(argv[0])
    except Exception:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
