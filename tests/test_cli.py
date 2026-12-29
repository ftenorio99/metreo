"""Testes do ponto de entrada mínimo da CLI (CA3)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import metreo
from metreo.interfaces.cli.main import build_parser, main


def _headless_env() -> dict[str, str]:
    """Retorna variáveis de ambiente sem sessão gráfica (headless)."""
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return env


def test_main_version_prints_version_and_returns_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`main(["--version"])` deve imprimir a versão em stdout e retornar 0."""
    exit_code = main(["--version"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.out == f"metreo {metreo.__version__}\n"
    assert captured.err == ""


def test_main_without_args_prints_help_and_returns_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`main([])` deve imprimir ajuda/uso em stdout e retornar 0."""
    exit_code = main([])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "uso: metreo" in captured.out
    assert "--version" in captured.out
    assert captured.err == ""


def test_main_help_ends_with_examples_block(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`main([])` deve terminar a ajuda com o bloco `Exemplos:`, depois dos comandos."""
    exit_code = main([])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    blocks = captured.out.rstrip("\n").split("\n\n")
    assert blocks[-1].splitlines()[0] == "Exemplos:"
    assert captured.out.index("opencode-go") < captured.out.index("\nExemplos:\n")


def test_main_help_flag_matches_output_without_args(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`main(["--help"])` deve produzir a mesma saída de `main([])`."""
    assert main([]) == 0
    without_args = capsys.readouterr()

    assert main(["--help"]) == 0
    with_flag = capsys.readouterr()

    assert with_flag.out == without_args.out
    assert with_flag.err == ""


def test_main_help_lists_one_described_example_per_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Abaixo de `Exemplos:` há nove linhas, cada uma com comando e descrição."""
    main([])
    lines = capsys.readouterr().out.split("\nExemplos:\n")[1].rstrip("\n").split("\n")
    commands = [
        "metreo claude install",
        "metreo claude collect",
        "metreo codex collect",
        "metreo antigravity collect",
        "metreo opencode-go collect",
        "metreo health collect",
        "metreo status",
        "metreo alerts",
        "metreo tui",
    ]

    assert len(lines) == len(commands)
    for line, command in zip(lines, commands, strict=True):
        assert line.strip().startswith(f"{command}  ")
        assert line.strip().removeprefix(command).strip()


@pytest.mark.parametrize(
    "command",
    [
        "",
        "claude",
        "claude install",
        "claude uninstall",
        "claude statusline",
        "codex",
        "codex collect",
        "antigravity",
        "antigravity collect",
        "opencode-go",
        "opencode-go collect",
        "opencode-go key",
        "opencode-go key set",
        "opencode-go key clear",
        "opencode-go key status",
        "health",
        "health collect",
        "status",
    ],
)
def test_help_is_in_portuguese(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Toda ajuda usa os textos fixos em português; só a raiz mostra `Exemplos:`."""
    exit_code = main([*command.split(), "--help"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    assert captured.out.startswith(f"uso: {f'metreo {command}'.strip()} [-h]")
    assert "\nopções:\n" in captured.out
    assert "mostra esta ajuda e encerra" in captured.out
    for english in ("usage:", "positional arguments", "options:", "show this help"):
        assert english not in captured.out
    has_positionals = command in ("", "claude", "codex", "antigravity", "opencode-go", "health")
    has_positionals = has_positionals or command == "opencode-go key"
    assert ("\nargumentos posicionais:\n" in captured.out) == has_positionals
    assert ("Exemplos:" in captured.out) == (command == "")


@pytest.mark.parametrize(
    ("command", "prog", "message"),
    [
        ("xyz", "metreo", "comando ou ação desconhecidos; escolha um dos listados no uso"),
        (
            "codex xyz",
            "metreo codex",
            "comando ou ação desconhecidos; escolha um dos listados no uso",
        ),
        ("--invalido", "metreo", "argumento não reconhecido; use --help para ver os aceitos"),
        ("codex collect --codex", "metreo codex collect", "a opção --codex exige um valor"),
        ("codex collect --force=x", "metreo codex collect", "a opção --force não aceita valor"),
        (
            "claude statusline",
            "metreo claude statusline",
            "faltam argumentos obrigatórios: --config-dir, --state-dir",
        ),
    ],
)
def test_usage_errors_are_in_portuguese(
    command: str, prog: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Erro de uso: código 2, linha de uso e `<prog>: erro: <mensagem>` em stderr."""
    exit_code = main(command.split())
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("uso: metreo")
    assert captured.err.endswith(f"\n{prog}: erro: {message}\n")


def test_unrecognized_parser_error_falls_back_to_generic_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Texto do `argparse` sem tradução cai na frase genérica, sem ser repetido."""
    with pytest.raises(SystemExit) as raised:
        build_parser().error("ambiguous option: --segredo could match --a, --b")

    assert raised.value.code == 2
    err = capsys.readouterr().err
    assert err.endswith("metreo: erro: argumentos inválidos; use --help para ver os aceitos\n")
    assert "segredo" not in err


@pytest.mark.parametrize(
    "command", ["claude", "codex", "antigravity", "opencode-go", "opencode-go key", "health"]
)
def test_subcommand_without_action_is_a_usage_error(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sem ação: código 2, uso do próprio subcomando e a orientação em stderr."""
    exit_code = main(command.split())
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith(f"uso: metreo {command} [-h]")
    assert captured.err.endswith(
        f"\nmetreo {command}: erro: falta uma ação; "
        f"use 'metreo {command} --help' para ver as disponíveis\n"
    )


def test_python_module_entrypoint_version_headless() -> None:
    """`python -m metreo --version` deve funcionar em ambiente headless."""
    result = subprocess.run(
        [sys.executable, "-m", "metreo", "--version"],
        capture_output=True,
        text=True,
        env=_headless_env(),
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout == f"metreo {metreo.__version__}\n"
    assert result.stderr == ""


def test_console_script_entrypoint_version_and_invalid_arg_headless() -> None:
    """O console script `metreo` instalado deve responder em ambiente headless."""
    script_path = Path(sys.executable).parent / "metreo"
    assert script_path.exists(), f"Console script não encontrado em {script_path}"

    version_result = subprocess.run(
        [str(script_path), "--version"],
        capture_output=True,
        text=True,
        env=_headless_env(),
        check=False,
    )
    assert version_result.returncode == 0
    assert version_result.stdout == f"metreo {metreo.__version__}\n"
    assert version_result.stderr == ""

    invalid_result = subprocess.run(
        [str(script_path), "--invalido"],
        capture_output=True,
        text=True,
        env=_headless_env(),
        check=False,
    )
    assert invalid_result.returncode == 2
    assert invalid_result.stdout == ""
    assert "erro: argumento não reconhecido" in invalid_result.stderr
    assert "--invalido" not in invalid_result.stderr
