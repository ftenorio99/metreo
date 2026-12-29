"""Ponto de entrada da CLI do METREO."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import metreo
from metreo import __version__
from metreo.interfaces.cli import (
    alerts,
    antigravity,
    claude,
    codex,
    health,
    opencode_go,
    status,
)
from metreo.interfaces.cli.parser import ArgumentParser

# O Python para o qual o Ubuntu compila o `gi` (ADR 0007).
_SYSTEM_PYTHON = "/usr/bin/python3"

_EXAMPLES = """\
Exemplos:
  metreo claude install       passa a statusLine do Claude Code pelo METREO
  metreo claude collect       consulta o limite do Claude Code sem sessão aberta
  metreo codex collect        coleta a franquia do Codex CLI
  metreo antigravity collect  coleta a franquia do Antigravity
  metreo opencode-go collect  coleta a franquia do OpenCode Go
  metreo health collect       consulta a saúde pública dos provedores
  metreo status               mostra a franquia já gravada, sem coletar
  metreo alerts               mostra os alertas ativos e os eventos das últimas 24 h
  metreo tui                  abre o painel interativo no terminal
"""


def build_parser() -> argparse.ArgumentParser:
    """Cria o parser de argumentos da CLI."""
    parser = ArgumentParser(
        prog="metreo",
        description="METREO — AI Resource Intelligence",
        epilog=_EXAMPLES,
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
    claude_collect = actions.add_parser(
        "collect", help="consulta o uso do Claude Code uma vez e grava o snapshot dele"
    )
    claude_collect.add_argument("--force", action="store_true", help="ignora o intervalo mínimo")
    statusline = actions.add_parser("statusline", help="chamado pelo Claude Code")
    statusline.add_argument("--config-dir", required=True)
    statusline.add_argument("--state-dir", required=True)
    codex_parser = commands.add_parser("codex", help="coleta de franquia do Codex CLI")
    codex_parser.set_defaults(help_parser=codex_parser)
    codex_actions = codex_parser.add_subparsers(dest="action")
    collect = codex_actions.add_parser(
        "collect", help="consulta o Codex uma vez e grava o snapshot dele"
    )
    collect.add_argument("--codex", help="caminho do executável codex (ex.: o do fnm ou nvm)")
    collect.add_argument("--force", action="store_true", help="ignora o intervalo mínimo")
    antigravity_parser = commands.add_parser(
        "antigravity", help="coleta de franquia do Antigravity"
    )
    antigravity_parser.set_defaults(help_parser=antigravity_parser)
    antigravity_actions = antigravity_parser.add_subparsers(dest="action")
    agy_collect = antigravity_actions.add_parser(
        "collect", help="consulta o Antigravity uma vez e grava o snapshot dele"
    )
    agy_collect.add_argument("--agy", help="caminho do executável agy")
    agy_collect.add_argument("--force", action="store_true", help="ignora o intervalo mínimo")
    go_parser = commands.add_parser("opencode-go", help="coleta de franquia do OpenCode Go")
    go_parser.set_defaults(help_parser=go_parser)
    go_actions = go_parser.add_subparsers(dest="action")
    go_collect = go_actions.add_parser(
        "collect", help="consulta a API do OpenCode Go uma vez e grava o snapshot dele"
    )
    go_collect.add_argument("--force", action="store_true", help="ignora o intervalo mínimo")
    key_parser = go_actions.add_parser("key", help="chave de API no cofre de segredos")
    key_parser.set_defaults(help_parser=key_parser)
    key_actions = key_parser.add_subparsers(dest="key_action")
    key_actions.add_parser("set", help="lê a chave sem eco (ou do stdin) e a grava no cofre")
    key_actions.add_parser("clear", help="remove do cofre a chave do METREO")
    key_actions.add_parser("status", help="informa de onde a chave viria, sem mostrá-la")
    health_parser = commands.add_parser("health", help="saúde pública dos provedores")
    health_parser.set_defaults(help_parser=health_parser)
    health_actions = health_parser.add_subparsers(dest="action")
    health_collect = health_actions.add_parser(
        "collect", help="consulta as páginas de status oficiais e grava o resultado"
    )
    health_collect.add_argument(
        "--provider",
        choices=("anthropic", "openai", "opencode", "google"),
        help="limita a consulta a um provedor",
    )
    health_collect.add_argument("--force", action="store_true", help="ignora o intervalo mínimo")
    status_parser = commands.add_parser("status", help="mostra a franquia já gravada, sem coletar")
    formats = status_parser.add_mutually_exclusive_group()
    for name, help_text in (
        ("json", "saída estruturada em um documento JSON"),
        ("statusline", "uma linha para a statusline, com o tempo até renovar"),
        ("tmux", "uma linha curta para o tmux"),
    ):
        formats.add_argument(
            f"--{name}", dest="format", action="store_const", const=name, help=help_text
        )
    alerts_parser = commands.add_parser(
        "alerts", help="alertas ativos e eventos das últimas 24 h, sem coletar"
    )
    alerts_parser.set_defaults(help_parser=alerts_parser)
    alerts_parser.add_argument(
        "--json", action="store_true", help="saída estruturada em um documento JSON"
    )
    alerts_actions = alerts_parser.add_subparsers(dest="action")
    pace = alerts_actions.add_parser("pace", help="mostra, liga ou desliga o alerta de ritmo")
    pace_options = pace.add_mutually_exclusive_group()
    pace_options.add_argument(
        "--deficit", metavar="PP", help="liga o alerta com este déficit do ICS, em pontos"
    )
    pace_options.add_argument("--off", action="store_true", help="desliga o alerta de ritmo")
    notify = alerts_actions.add_parser(
        "notify", help="mostra, liga ou desliga as notificações do desktop"
    )
    notify_options = notify.add_mutually_exclusive_group()
    notify_options.add_argument("--on", action="store_true", help="liga as notificações")
    notify_options.add_argument("--off", action="store_true", help="desliga as notificações")
    commands.add_parser("tui", help="painel interativo no terminal")
    commands.add_parser("indicator", help="indicador no painel do GNOME")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Executa a CLI e retorna o código de saída inteiro."""
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1

    if args.command == "status":
        return status.status(args.format)

    if args.command == "alerts":
        if args.action is None:
            return alerts.show("json" if args.json else None)
        if not args.json:
            if args.action == "notify":
                return alerts.notify(args.on, args.off)
            return alerts.pace(args.deficit, args.off)
        try:
            args.help_parser.error(f"--json não vale com {args.action}")
        except SystemExit as exc:
            return int(exc.code)

    if args.command == "tui":
        # A CLI não importa a TUI (ADR 0001): o processo é trocado, e só ele carrega o Textual.
        os.execv(sys.executable, [sys.executable, "-I", "-m", "metreo.interfaces.tui"])

    if args.command == "indicator":
        return _indicator()

    if args.command == "claude":
        if args.action == "install":
            return claude.install()
        if args.action == "uninstall":
            return claude.uninstall()
        if args.action == "statusline":
            return claude.statusline(args.config_dir, args.state_dir)
        if args.action == "collect":
            # Sem avaliar alertas: isso consultaria o cofre a cada consulta.
            return claude.collect(args.force)

    if args.command == "codex" and args.action == "collect":
        return alerts.after_collect(codex.collect(args.codex, args.force))

    if args.command == "antigravity" and args.action == "collect":
        return alerts.after_collect(antigravity.collect(args.agy, args.force))

    if args.command == "health" and args.action == "collect":
        return alerts.after_collect(health.collect(args.provider, args.force))

    if args.command == "opencode-go":
        if args.action == "collect":
            return alerts.after_collect(opencode_go.collect(args.force))
        if args.action == "key":
            if args.key_action == "set":
                return opencode_go.key_set()
            if args.key_action == "clear":
                return opencode_go.key_clear()
            if args.key_action == "status":
                return opencode_go.key_status()

    # Sem comando nenhum, exibe a ajuda em stdout.
    if args.command is None:
        parser.print_help()
        return 0

    # Comando sem ação é erro de uso.
    try:
        args.help_parser.error(args.help_parser.missing_action)
    except SystemExit as exc:
        return int(exc.code)


def _indicator() -> int:
    """Troca o processo pelo Python do sistema, sem importar o pacote `gnome`."""
    entry = Path(metreo.__file__).parent / "interfaces" / "gnome" / "__main__.py"
    command = [_SYSTEM_PYTHON, "-I", str(entry), "--python", sys.executable]
    try:
        os.execv(_SYSTEM_PYTHON, command)
    except OSError:
        print(
            "metreo: não foi possível executar /usr/bin/python3; "
            "use `metreo tui` ou `metreo status`",
            file=sys.stderr,
        )
    return 1
