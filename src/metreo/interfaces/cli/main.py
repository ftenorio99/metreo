"""Ponto de entrada da CLI do METREO."""

import argparse
from collections.abc import Sequence

from metreo import __version__
from metreo.interfaces.cli import claude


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
    commands = parser.add_subparsers(dest="command")
    claude_parser = commands.add_parser("claude", help="captura de franquia do Claude Code")
    claude_parser.set_defaults(help_parser=claude_parser)
    actions = claude_parser.add_subparsers(dest="action")
    actions.add_parser("install", help="passa a entrada da statusLine pelo METREO")
    actions.add_parser("uninstall", help="devolve a statusLine anterior")
    statusline = actions.add_parser("statusline", help="chamado pelo Claude Code")
    statusline.add_argument("--config-dir", required=True)
    statusline.add_argument("--state-dir", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Executa a CLI e retorna o código de saída inteiro."""
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1

    if args.command == "claude":
        if args.action == "install":
            return claude.install()
        if args.action == "uninstall":
            return claude.uninstall()
        if args.action == "statusline":
            return claude.statusline(args.config_dir, args.state_dir)
        parser = args.help_parser

    # Sem um comando a executar, exibe a ajuda em stdout.
    parser.print_help()
    return 0
