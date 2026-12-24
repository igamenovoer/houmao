"""Packaging entrypoint, distribution inventory, and package-boundary tests."""

from __future__ import annotations

import ast
from pathlib import Path
import tomllib


REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWED_CCCC_HOUMAO_IMPORT_PREFIXES = (
    "houmao.gateway.plugins",
    "houmao.gateway.access",
)


def _iter_imported_modules(path: Path) -> set[str]:
    """Return every top-level or dotted module name imported in one Python file."""

    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_packaged_console_scripts_and_entry_points_expose_retained_surfaces() -> None:
    """Core Houmao metadata exposes all four retained CLIs and bundled CCCC entry points."""

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    scripts = pyproject["project"]["scripts"]
    assert scripts == {
        "houmao-mgr": "houmao.srv_ctrl.cli:main",
        "houmao-passive-server": "houmao.passive_server.cli:main",
        "houmao-cccc": "houmao_cccc.cli:main",
        "houmao-cccc-gateway": "houmao_cccc.server:main",
    }
    assert "houmao-server" not in scripts
    assert "houmao-cli" not in scripts

    entry_points = pyproject["project"]["entry-points"]
    assert entry_points["houmao.gateway_plugins"] == {
        "cccc": "houmao_cccc.definition:definition",
    }
    assert entry_points["houmao.managed_commands"] == {
        "cccc": "houmao_cccc.managed:commands",
    }


def test_hatch_distribution_inventory_bundles_houmao_and_houmao_cccc() -> None:
    """Wheel and sdist inventories include src/houmao and src/houmao_cccc only."""

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    hatch = pyproject["tool"]["hatch"]["build"]

    wheel = hatch["targets"]["wheel"]
    assert wheel["packages"] == ["src/houmao", "src/houmao_cccc"]
    assert wheel["only-include"] == ["src/houmao", "src/houmao_cccc"]

    sdist = hatch["targets"]["sdist"]
    assert sdist["only-include"] == [
        "src/houmao",
        "src/houmao_cccc",
        "README.md",
        "LICENSE",
        "NOTICE",
        "pyproject.toml",
    ]


def test_houmao_and_houmao_cccc_maintain_one_way_public_sdk_import_boundary() -> None:
    """Core houmao never imports houmao_cccc, and houmao_cccc imports only public SDK modules."""

    core_violations: list[tuple[str, str]] = []
    for path in sorted((REPO_ROOT / "src/houmao").rglob("*.py")):
        for module in sorted(_iter_imported_modules(path)):
            if module == "houmao_cccc" or module.startswith("houmao_cccc."):
                core_violations.append((str(path.relative_to(REPO_ROOT)), module))
    assert core_violations == []

    cccc_violations: list[tuple[str, str]] = []
    for path in sorted((REPO_ROOT / "src/houmao_cccc").rglob("*.py")):
        for module in sorted(_iter_imported_modules(path)):
            if module == "houmao" or module.startswith("houmao."):
                if not any(
                    module == prefix or module.startswith(f"{prefix}.")
                    for prefix in ALLOWED_CCCC_HOUMAO_IMPORT_PREFIXES
                ):
                    cccc_violations.append((str(path.relative_to(REPO_ROOT)), module))
    assert cccc_violations == []
