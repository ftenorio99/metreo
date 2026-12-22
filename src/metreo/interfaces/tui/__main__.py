"""Entrada da TUI: `python -m metreo.interfaces.tui`, chamada por `metreo tui`."""

import sys

_NO_TERMINAL = "metreo: a TUI precisa de um terminal interativo"
_INTERNAL_ERROR = "metreo: erro interno do METREO"


def main() -> int:
    streams = (sys.stdin, sys.stdout, sys.stderr)
    if not all(stream is not None and stream.isatty() for stream in streams):
        print(_NO_TERMINAL, file=sys.stderr)
        return 1
    collections = None
    try:
        from .app import MetreoApp
        from .collection import Collections

        collections = Collections()
        app = MetreoApp(collections)
        app.run()
        failed, code = app.failed, app.return_code or 0
    except Exception:
        failed, code = True, 1
    finally:
        if collections is not None:
            collections.wait()
    if failed:
        print(_INTERNAL_ERROR, file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
