"""Entrada de `metreo indicator`, rodada pelo Python do sistema (ADR 0007).

Até a versão ser conferida, só a biblioteca padrão e uma sintaxe que um Python antigo aceita.
"""

import argparse
import os
import sys

_SUGGESTION = "use `metreo tui` ou `metreo status`"
_PACKAGES = "sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1"


def _fail(cause, packages=False):
    print("metreo: " + cause + "; " + _SUGGESTION, file=sys.stderr)
    if packages:
        print("instale os pacotes: " + _PACKAGES, file=sys.stderr)
    return 1


def _run(python):
    from functools import partial

    from metreo.interfaces.gnome import backend, collection, indicator, state, terminal

    try:
        gtk = backend.load()
    except backend.AlreadyRunning:
        print("metreo: o indicador já está aberto", file=sys.stderr)
        return 0
    except backend.Unavailable as error:
        return _fail(error.cause, error.packages)
    opener = partial(terminal.open_terminal, python=python)
    collector = collection.ClaudeCollection(python)
    try:
        indicator.Indicator(gtk, state.StateReader(), opener, collection=collector).start()
        gtk.run()
    finally:
        collector.close()
    return 0


def main(argv=None):
    if sys.version_info < (3, 14):  # noqa: UP036
        return _fail("o indicador precisa do Python 3.14 ou mais novo em /usr/bin/python3")
    parser = argparse.ArgumentParser(prog="metreo indicator")
    parser.add_argument("--python", required=True)
    args = parser.parse_args(argv)
    # A raiz do pacote vai no fim: os módulos do sistema, como o `gi`, têm precedência.
    here = os.path.abspath(__file__)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(here))))
    if root not in sys.path:
        sys.path.append(root)
    try:
        return _run(args.python)
    except KeyboardInterrupt:
        return 0
    except Exception:
        return _fail("erro interno do METREO")


if __name__ == "__main__":
    sys.exit(main())
