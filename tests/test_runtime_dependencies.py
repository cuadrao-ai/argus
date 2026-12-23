"""Runtime code imports only packages that the production install provides.

The production API installs with `poetry install --only main`, so a package that
only a dev or other non-main group brings in is missing there at startup.
"""

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOTS = ("src", "workflows")

def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _read_toml(name: str) -> dict:
    return tomllib.loads((REPO_ROOT / name).read_text(encoding="utf-8"))


def _lock_groups() -> dict[str, frozenset[str]]:
    return {
        _canonical(package["name"]): frozenset(package.get("groups", ()))
        for package in _read_toml("poetry.lock")["package"]
    }


def _first_party() -> frozenset[str]:
    packages = _read_toml("pyproject.toml")["tool"]["poetry"]["packages"]
    return frozenset({package["include"] for package in packages} | {"workflows"})


def _runtime_imports() -> dict[str, set[str]]:
    imports: dict[str, set[str]] = {}
    for root in RUNTIME_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                else:
                    continue
                for module in modules:
                    imports.setdefault(module.partition(".")[0], set()).add(
                        path.relative_to(REPO_ROOT).as_posix()
                    )
    return imports


def test_runtime_imports_come_from_the_main_dependency_group() -> None:
    imports = _runtime_imports()
    lock_groups = _lock_groups()
    installed = packages_distributions()
    skipped = set(sys.stdlib_module_names) | _first_party()

    missing_from_main = {}
    for module, files in sorted(imports.items()):
        if module in skipped:
            continue
        groups = {
            distribution: sorted(lock_groups.get(_canonical(distribution), ()))
            for distribution in sorted(installed.get(module, ()))
        }
        if not any("main" in group for group in groups.values()):
            missing_from_main[module] = {"lock_groups": groups, "files": sorted(files)}

    assert missing_from_main == {}
