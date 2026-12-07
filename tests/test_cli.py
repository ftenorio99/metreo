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
