"""Testes da estrutura do pacote e independência da Fábrica Next (CA1)."""

import importlib
from pathlib import Path

import metreo

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_METREO_DIR = REPO_ROOT / "src" / "metreo"

EXPECTED_MODULES = (
    "metreo",
    "metreo.core",
    "metreo.collectors",
    "metreo.storage",
    "metreo.intelligence",
    "metreo.interfaces",
    "metreo.interfaces.cli",
    "metreo.interfaces.tui",
    "metreo.interfaces.gnome",
    "metreo.interfaces.notifications",
)


def test_expected_layers_are_importable() -> None:
    """Todas as camadas previstas na SPEC-3 devem existir e ser importáveis."""
    for module_name in EXPECTED_MODULES:
        module = importlib.import_module(module_name)
        assert module is not None


def test_package_exposes_non_empty_version() -> None:
    """O pacote raiz deve expor __version__ não vazio."""
    assert isinstance(metreo.__version__, str)
    assert metreo.__version__.strip() != ""


def test_package_has_no_fabrica_next_dependency_or_reference() -> None:
    """O pacote e o pyproject.toml não podem depender nem referenciar a Fábrica Next."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "fabrica" not in pyproject_text

    py_files = sorted(SRC_METREO_DIR.rglob("*.py"))
    assert py_files, "Nenhum arquivo .py encontrado em src/metreo/"

    for py_file in py_files:
        content = py_file.read_text(encoding="utf-8").lower()
        assert "fabrica" not in content, (
            f"Referência inesperada à Fábrica Next encontrada em {py_file.relative_to(REPO_ROOT)}"
        )
