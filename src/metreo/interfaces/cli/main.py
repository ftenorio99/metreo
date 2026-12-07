"""Ponto de entrada mínimo da CLI do METREO."""

import argparse
from collections.abc import Sequence

from metreo import __version__


def build_parser() -> argparse.ArgumentParser:
    """Cria o parser de argumentos da CLI."""
    parser = argparse.ArgumentParser(
        prog="metreo",
        description="METREO — AI Resource Intelligence",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"metreo {__version__}",
        help="exibe a versão instalada do METREO e encerra",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Executa a CLI e retorna o código de saída inteiro."""
    parser = build_parser()
    try:
        parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1

    # Sem argumentos ou opções que encerram o fluxo, exibe a ajuda em stdout.
    parser.print_help()
    return 0
