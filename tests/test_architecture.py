"""Verificador estático de fronteiras arquiteturais via AST (CA2)."""

import ast
import os
from pathlib import Path

import pytest

from metreo.interfaces.notifications import delivery

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_METREO_DIR = REPO_ROOT / "src" / "metreo"

KNOWN_TOP_SUBLAYERS = frozenset(
    {"__main__", "core", "collectors", "storage", "intelligence", "interfaces"}
)
KNOWN_INTERFACE_SURFACES = frozenset({"cli", "tui", "gnome", "notifications"})

# Matriz de dependências permitidas dentro do pacote `metreo` (SPEC-3 / ADR 0001).
ALLOWED_IMPORTS: dict[str, frozenset[str]] = {
    "metreo": frozenset({"metreo"}),
    "metreo.__main__": frozenset({"metreo", "metreo.interfaces.cli"}),
    "metreo.core": frozenset({"metreo", "metreo.core"}),
    "metreo.collectors": frozenset({"metreo", "metreo.core", "metreo.collectors"}),
    "metreo.storage": frozenset({"metreo", "metreo.core", "metreo.storage"}),
    "metreo.intelligence": frozenset({"metreo", "metreo.core", "metreo.intelligence"}),
    "metreo.interfaces": frozenset({"metreo", "metreo.core"}),
    "metreo.interfaces.cli": frozenset(
        {
            "metreo",
            "metreo.core",
            "metreo.collectors",
            "metreo.storage",
            "metreo.intelligence",
            "metreo.interfaces.cli",
            "metreo.interfaces.notifications",
        }
    ),
    "metreo.interfaces.tui": frozenset(
        {
            "metreo",
            "metreo.core",
            "metreo.collectors",
            "metreo.storage",
            "metreo.intelligence",
            "metreo.interfaces.tui",
        }
    ),
    "metreo.interfaces.gnome": frozenset(
        {
            "metreo",
            "metreo.core",
            "metreo.collectors",
            "metreo.storage",
            "metreo.intelligence",
            "metreo.interfaces.gnome",
        }
    ),
    "metreo.interfaces.notifications": frozenset(
        {
            "metreo",
            "metreo.core",
            "metreo.storage",
            "metreo.intelligence",
            "metreo.interfaces.notifications",
        }
    ),
}


def _classify_layer(target: str) -> str | None:
    """Classifica um caminho de módulo na camada correspondente dentro de `metreo`."""
    if target != "metreo" and not target.startswith("metreo."):
        return None

    parts = target.split(".")
    if len(parts) == 1:
        return "metreo"

    if parts[1] == "secret_store":
        return "metreo"

    if parts[1] == "interfaces":
        if len(parts) == 2:
            return "metreo.interfaces"
        return f"metreo.interfaces.{parts[2]}"

    return f"metreo.{parts[1]}"


def _resolve_import_from_targets(
    node: ast.ImportFrom,
    module_name: str,
    *,
    is_package: bool,
) -> list[str]:
    """Resolve os destinos completos referenciados por um nó `ast.ImportFrom`."""
    if node.level == 0:
        base_module = node.module or ""
    else:
        package_parts = module_name.split(".") if is_package else module_name.split(".")[:-1]
        up = node.level - 1
        if up > len(package_parts):
            return []
        base_parts = package_parts[: len(package_parts) - up] if up > 0 else list(package_parts)
        if node.module:
            base_parts.extend(node.module.split("."))
        base_module = ".".join(base_parts)

    if not base_module:
        return []

    if base_module == "metreo":
        targets: list[str] = []
        for alias in node.names:
            if alias.name in KNOWN_TOP_SUBLAYERS:
                targets.append(f"metreo.{alias.name}")
            else:
                targets.append("metreo")
        return targets

    if base_module == "metreo.interfaces":
        targets = []
        for alias in node.names:
            if alias.name in KNOWN_INTERFACE_SURFACES:
                targets.append(f"metreo.interfaces.{alias.name}")
            else:
                targets.append("metreo.interfaces")
        return targets

    return [base_module]


def find_boundary_violations(
    source: str,
    module_name: str,
    *,
    is_package: bool = False,
) -> list[str]:
    """Analisa a AST de um módulo e retorna violações de fronteira de importação."""
    source_layer = _classify_layer(module_name)
    if source_layer is None:
        return []

    allowed = ALLOWED_IMPORTS.get(source_layer)
    if allowed is None:
        return [f"Camada desconhecida para módulo de origem '{module_name}' ({source_layer})"]

    tree = ast.parse(source, filename=module_name)
    violations: list[str] = []

    for node in ast.walk(tree):
        raw_targets: list[str] = []
        if isinstance(node, ast.Import):
            raw_targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            raw_targets = _resolve_import_from_targets(node, module_name, is_package=is_package)

        for target in raw_targets:
            target_layer = _classify_layer(target)
            if target_layer is None:
                continue
            if target_layer not in allowed:
                violations.append(
                    f"{module_name} (camada {source_layer}, linha {node.lineno}): "
                    f"import proibido de '{target}' (camada {target_layer})"
                )

    return violations


def _path_to_module_name(py_file: Path) -> tuple[str, bool]:
    """Converte um caminho em `src/metreo/` para `(module_name, is_package)`."""
    relative = py_file.relative_to(REPO_ROOT / "src")
    is_package = py_file.name == "__init__.py"
    parts = relative.parts[:-1] if is_package else (*relative.parts[:-1], relative.stem)
    return ".".join(parts), is_package


def test_repository_respects_architecture_boundaries() -> None:
    """Todos os módulos em `src/metreo/` devem respeitar a matriz de fronteiras."""
    py_files = sorted(SRC_METREO_DIR.rglob("*.py"))
    assert py_files, "Nenhum arquivo .py encontrado em src/metreo/"

    all_violations: list[str] = []
    for py_file in py_files:
        module_name, is_package = _path_to_module_name(py_file)
        source = py_file.read_text(encoding="utf-8")
        all_violations.extend(find_boundary_violations(source, module_name, is_package=is_package))

    assert all_violations == [], "\n".join(all_violations)


def _imports_gi(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        if any(name.split(".")[0] == "gi" for name in names):
            return True
    return False


def test_only_the_backends_import_gi() -> None:
    """Issue #67, CA20; issue #68, CA17."""
    found = [
        path.relative_to(SRC_METREO_DIR).as_posix()
        for path in sorted(SRC_METREO_DIR.rglob("*.py"))
        if _imports_gi(path.read_text(encoding="utf-8"))
    ]
    assert found == ["interfaces/gnome/backend.py", "interfaces/notifications/backend.py"]


def test_tests_never_reach_the_real_session_bus(fake_vault) -> None:
    """Issue #68, CA17: o auxiliar fica com um D-Bus que não existe e com um backend falso."""
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={fake_vault}/no-bus"
    assert "XDG_RUNTIME_DIR" not in os.environ
    assert delivery.run_backend.__module__ == "conftest"


@pytest.mark.parametrize(
    ("module_name", "is_package", "source", "expected_target"),
    [
        # Imports absolutos proibidos
        (
            "metreo.collectors.claude",
            False,
            "from metreo.storage import store\n",
            "metreo.storage",
        ),
        (
            "metreo.core.models",
            False,
            "import metreo.interfaces.tui\n",
            "metreo.interfaces.tui",
        ),
        (
            "metreo",
            True,
            "from metreo import core\n",
            "metreo.core",
        ),
        (
            "metreo.__main__",
            False,
            "from metreo.interfaces.tui import app\n",
            "metreo.interfaces.tui",
        ),
        (
            "metreo.interfaces",
            True,
            "from metreo.interfaces import cli\n",
            "metreo.interfaces.cli",
        ),
        (
            "metreo.interfaces.cli.main",
            False,
            "import metreo.interfaces.gnome\n",
            "metreo.interfaces.gnome",
        ),
        # A entrega é só da CLI, e não importa outra superfície (issue #68, CA17).
        (
            "metreo.interfaces.tui.app",
            False,
            "from metreo.interfaces.notifications import delivery\n",
            "metreo.interfaces.notifications",
        ),
        (
            "metreo.interfaces.gnome.state",
            False,
            "from ..notifications import delivery\n",
            "metreo.interfaces.notifications",
        ),
        (
            "metreo.interfaces.notifications.delivery",
            False,
            "from metreo.interfaces import cli\n",
            "metreo.interfaces.cli",
        ),
        # Imports relativos proibidos em módulos comuns (is_package=False)
        (
            "metreo.collectors.claude",
            False,
            "from ..storage import state\n",
            "metreo.storage",
        ),
        (
            "metreo.interfaces.cli.main",
            False,
            "from ..gnome import indicator\n",
            "metreo.interfaces.gnome",
        ),
        # Imports relativos proibidos em pacotes (__init__.py, is_package=True)
        (
            "metreo.collectors",
            True,
            "from ..storage import state\n",
            "metreo.storage",
        ),
        (
            "metreo.interfaces.cli",
            True,
            "from ..gnome import indicator\n",
            "metreo.interfaces.gnome",
        ),
        (
            "metreo.interfaces",
            True,
            "from . import tui\n",
            "metreo.interfaces.tui",
        ),
    ],
)
def test_find_boundary_violations_rejects_forbidden_imports(
    module_name: str,
    is_package: bool,
    source: str,
    expected_target: str,
) -> None:
    """Casos negativos sintéticos devem detectar origem e destino proibido."""
    violations = find_boundary_violations(source, module_name, is_package=is_package)
    assert len(violations) == 1
    assert module_name in violations[0]
    assert expected_target in violations[0]


@pytest.mark.parametrize(
    ("module_name", "is_package", "source"),
    [
        ("metreo.interfaces.cli.main", False, "from metreo import __version__\n"),
        ("metreo.collectors.claude", False, "from ..core import contracts\n"),
        ("metreo.collectors", True, "from ..core import contracts\n"),
        ("metreo.interfaces.cli.main", False, "from metreo.storage import repo\n"),
        ("metreo.__main__", False, "from metreo.interfaces.cli.main import main\n"),
        (
            "metreo.interfaces.cli.alerts",
            False,
            "from metreo.interfaces.notifications import delivery\n",
        ),
    ],
)
def test_find_boundary_violations_allows_valid_imports(
    module_name: str,
    is_package: bool,
    source: str,
) -> None:
    """Imports permitidos pela matriz não devem gerar violações."""
    assert find_boundary_violations(source, module_name, is_package=is_package) == []
