"""Entrada da TUI: `python -m metreo.interfaces.tui`, chamada por `metreo tui`."""

import os
import sys

_NO_TERMINAL = "metreo: a TUI precisa de um terminal interativo"
_INTERNAL_ERROR = "metreo: erro interno do METREO"
# Com elas, o Textual grava toda tecla em arquivo, inclusive a chave digitada.
_DEBUG_VARIABLES = ("TEXTUAL", "TEXTUAL_DEBUG", "TEXTUAL_LOG")


def main() -> int:
    streams = (sys.stdin, sys.stdout, sys.stderr)
    if not all(stream is not None and stream.isatty() for stream in streams):
        print(_NO_TERMINAL, file=sys.stderr)
        return 1
    # Antes de importar o app: o Textual lê as variáveis ao ser importado.
    for name in _DEBUG_VARIABLES:
        os.environ.pop(name, None)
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


def run() -> None:
    try:
        code = main()
    except KeyboardInterrupt:
        # `Ctrl+C` fora do app, que só trata o sinal depois de abrir (ex.: Textual carregando).
        code = 0
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except OSError:
        # Terminal fechado (`SIGHUP`): a descarga final do interpretador trocaria o código por 120.
        os._exit(code)
    sys.exit(code)


if __name__ == "__main__":
    run()
