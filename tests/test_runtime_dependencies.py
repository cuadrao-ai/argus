"""Runtime code imports only packages that the production install provides.

The production API installs with `poetry install --only main`, so a package that
only a dev or other non-main group brings in is missing there at startup.
"""

import ast
import inspect
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOTS = ("src", "workflows")
# workflows/main.py guards these with try/except ModuleNotFoundError. Only the
# hosted workflow service runs it, and that service installs the workflows group
# for render_sdk. proof is the sibling module when the file runs as a script.
GUARDED_IMPORTS = {"render_sdk": "workflows/main.py", "proof": "workflows/main.py"}


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _read_toml(name: str) -> dict:
    return tomllib.loads((REPO_ROOT / name).read_text(encoding="utf-8"))


def _lock_groups() -> dict[str, frozenset[str]]:
    return {
        _canonical(package["name"]): frozenset(package.get("groups", ()))
        for package in _read_toml("poetry.lock")["package"]
    }


def _installed_distributions() -> dict[str, set[str]]:
    # Python 3.10's packages_distributions() reads only top_level.txt, which most
    # wheels omit. Infer from the installed files the way Python 3.11 does.
    by_module: dict[str, set[str]] = {}
    for distribution in distributions():
        declared = (distribution.read_text("top_level.txt") or "").split()
        inferred = {
            path.parts[0] if len(path.parts) > 1 else inspect.getmodulename(path.name)
            for path in distribution.files or ()
        }
        for module in declared or inferred:
            if module and module.isidentifier():
                by_module.setdefault(module, set()).add(distribution.metadata["Name"])
    return by_module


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
    installed = _installed_distributions()
    skipped = set(sys.stdlib_module_names) | _first_party()

    missing_from_main = {}
    for module, files in sorted(imports.items()):
        unguarded = sorted(files - {GUARDED_IMPORTS.get(module)})
        if module in skipped or not unguarded:
            continue
        groups = {
            distribution: sorted(lock_groups.get(_canonical(distribution), ()))
            for distribution in sorted(installed.get(module, ()))
        }
        if not any("main" in group for group in groups.values()):
            missing_from_main[module] = {"lock_groups": groups, "files": unguarded}

    stale_guards = {
        module: file
        for module, file in GUARDED_IMPORTS.items()
        if file not in imports.get(module, ())
    }
    assert stale_guards == {}
    assert missing_from_main == {}
