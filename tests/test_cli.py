"""Testes do ponto de entrada mínimo da CLI (CA3)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import metreo
from metreo.interfaces.cli.main import main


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
    assert "usage: metreo" in captured.out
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
    """Abaixo de `Exemplos:` há quatro linhas, cada uma com comando e descrição."""
    main([])
    lines = capsys.readouterr().out.split("\nExemplos:\n")[1].rstrip("\n").split("\n")
    commands = [
        "metreo claude install",
        "metreo codex collect",
        "metreo antigravity collect",
        "metreo opencode-go collect",
    ]

    assert len(lines) == len(commands)
    for line, command in zip(lines, commands, strict=True):
        assert line.strip().startswith(f"{command}  ")
        assert line.strip().removeprefix(command).strip()


@pytest.mark.parametrize(
    "argv",
    [
        ["claude"],
        ["claude", "--help"],
        ["claude", "install", "--help"],
        ["codex"],
        ["codex", "collect", "--help"],
        ["antigravity"],
        ["antigravity", "collect", "--help"],
        ["opencode-go"],
        ["opencode-go", "collect", "--help"],
        ["opencode-go", "key"],
        ["opencode-go", "key", "--help"],
    ],
)
def test_subcommand_help_has_no_examples(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """As ajudas dos subcomandos não mostram o bloco `Exemplos:`."""
    exit_code = main(argv)
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "usage: metreo" in captured.out
    assert "Exemplos:" not in captured.out


def test_main_invalid_arg_returns_two_and_writes_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Argumento desconhecido deve retornar 2 e escrever erro/uso em stderr."""
    exit_code = main(["--invalido"])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "--invalido" in captured.err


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
    assert "--invalido" in invalid_result.stderr
