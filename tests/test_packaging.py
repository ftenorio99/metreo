"""Empacotamento: o que se confere sem gerar o `.deb` (ADR 0010).

O pacote em si é verificado por `packaging/verify-deb.sh`, num job próprio do CI.
"""

import re
import tomllib
from pathlib import Path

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


def test_package_version_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert metreo.__version__ == project["version"]


def test_readme_uses_checkout_commands_only_in_checkout_sections():
    offending = [
        title
        for title, text in readme_sections()
        if title not in CHECKOUT_SECTIONS and ("uv run" in text or ".venv/" in text)
    ]

    assert offending == []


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
