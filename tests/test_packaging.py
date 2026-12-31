"""Empacotamento: o que se confere sem gerar o `.deb` (ADR 0010).

O pacote em si é verificado por `packaging/verify-deb.sh`, num job próprio do CI.
"""

import re
import tomllib
from pathlib import Path

import pytest

import metreo

ROOT = Path(__file__).resolve().parents[1]
# Só no clone: desenvolver, gerar o pacote e sair do checkout.
CHECKOUT_SECTIONS = {"Desenvolvimento", "Gerar o pacote", "Migrar do checkout"}


def readme_sections():
    """Pares (título, texto) do README, um por título; `#` dentro de bloco de código não conta."""
    sections = [("", [])]
    fenced = False
    for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            fenced = not fenced
        heading = None if fenced else re.match(r"#{1,6} (.+)", line)
        if heading:
            sections.append((heading[1].strip(), []))
        else:
            sections[-1][1].append(line)
    return [(title, "\n".join(lines)) for title, lines in sections]


def offending_sections(sections):
    """Seções fora do checkout com `uv run` ou `.venv`; a menção `.venv` isolada vale."""
    return [
        title
        for title, text in sections
        if title not in CHECKOUT_SECTIONS
        and ("uv run" in text or ".venv" in text.replace("`.venv`", ""))
    ]


def test_package_version_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert metreo.__version__ == project["version"]


def test_readme_uses_checkout_commands_only_in_checkout_sections():
    assert offending_sections(readme_sections()) == []


@pytest.mark.parametrize(
    "text",
    [
        "Apague ~/.venv.",
        "```bash\nrm -rf ~/.venv\n```",
        "```bash\nsource .venv\n```",
        "Chame `.venv/bin/metreo`.",
    ],
)
def test_venv_path_is_rejected_outside_checkout_sections(text):
    assert offending_sections([("Remover", text)]) == ["Remover"]


def test_isolated_venv_mention_is_accepted():
    assert offending_sections([("Solução de problemas", "(um `.venv` ativado)")]) == []


@pytest.mark.parametrize("title", sorted(CHECKOUT_SECTIONS))
def test_venv_paths_are_accepted_in_checkout_sections(title):
    text = "~/.venv\n```bash\nrm -rf ~/.venv\nsource .venv\n.venv/bin/metreo\n```"

    assert offending_sections([(title, text)]) == []


def test_uv_run_is_rejected_outside_checkout_sections():
    assert offending_sections([("Instalar", "uv run metreo")]) == ["Instalar"]


def test_readme_has_installation_sections():
    titles = [title for title, _ in readme_sections()]

    start = titles.index("Instalação")
    assert titles[start + 1 : start + 8] == [
        "Gerar o pacote",
        "Instalar",
        "Atualizar",
        "Reverter",
        "Remover",
        "Migrar do checkout",
        "Solução de problemas",
    ]
