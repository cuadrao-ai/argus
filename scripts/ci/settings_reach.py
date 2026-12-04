"""The settings one entry point can read, found by following the code.

``settings_reads`` knows how a setting read looks. This module narrows it to
the code one function or class can reach, so a service that starts running
that entry point can be checked for the settings it then needs.

The graph is over top-level definitions. A function or class reaches every
definition its body names, whole classes at a time, so a class brings the
settings of all its methods. Annotations are skipped: they name types, they
do not run. A module's import-time code is reached with any of its
definitions, and through it the import-time code of the modules it imports.
"""

from __future__ import annotations

import ast
from pathlib import Path

from scripts.ci.settings_reads import _Reader

Definition = tuple[str, str]
#: The name of a module's import-time code in the graph.
IMPORT_TIME = ""
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def reads_under(root: Path, module: str, name: str) -> frozenset[str]:
    """Every setting name the code reachable from ``module.name`` reads."""
    return _Reach(root).reads((module, name))


def _running(node: ast.AST) -> list[ast.AST]:
    skipped: set[int] = set()
    for sub in ast.walk(node):
        for field in ("annotation", "returns"):
            note = getattr(sub, field, None)
            if isinstance(note, ast.AST):
                skipped.update(id(inner) for inner in ast.walk(note))
    return [sub for sub in ast.walk(node) if id(sub) not in skipped]


class _Reach:
    def __init__(self, root: Path) -> None:
        self.reader = _Reader(root)
        self.reader.load()
        self.mods = self.reader.mods
        self.defs = {
            qual: {
                stmt.name: stmt for stmt in tree.body if isinstance(stmt, _DEFINITIONS)
            }
            for qual, tree in self.mods.items()
        }
        self.imports = {
            qual: self._imports(qual, tree) for qual, tree in self.mods.items()
        }

    def reads(self, entry: Definition) -> frozenset[str]:
        if entry[1] not in self.defs.get(entry[0], {}):
            raise LookupError(f"{entry[0]}.{entry[1]} is not a top-level definition")
        seen: set[Definition] = set()
        stack = [entry]
        while stack:
            node = stack.pop()
            if node not in seen:
                seen.add(node)
                stack.extend(self._edges(node) - seen)
        names: set[str] = set()
        for qual, name in seen:
            self.reader.names.clear()
            self.reader._walk(self._body(qual, name), dict(self.reader.binds[qual]), qual)
            names |= self.reader.names
        return frozenset(names)

    def _body(self, qual: str, name: str) -> list[ast.stmt]:
        if name != IMPORT_TIME:
            return [self.defs[qual][name]]
        return [
            stmt for stmt in self.mods[qual].body if not isinstance(stmt, _DEFINITIONS)
        ]

    def _imports(self, qual: str, tree: ast.Module) -> dict[str, tuple[str, str | None]]:
        """Every name an import binds anywhere in the module, function bodies included."""
        package = any(other.startswith(qual + ".") for other in self.mods)
        found: dict[str, tuple[str, str | None]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = qual.split(".")
                    parts = parts[: len(parts) - node.level + (1 if package else 0)]
                    base = ".".join([*parts, *([node.module] if node.module else [])])
                for alias in node.names:
                    found[alias.asname or alias.name] = (base, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        found[alias.asname] = (alias.name, None)
        return found

    def _resolve(
        self, qual: str, name: str, seen: tuple[Definition, ...] = ()
    ) -> Definition | None:
        """The definition a module-level name stands for, through re-exports."""
        if (qual, name) in seen or qual not in self.mods:
            return None
        if name in self.defs[qual]:
            return (qual, name)
        target = self.imports[qual].get(name)
        if target is None:
            return (qual, IMPORT_TIME)
        base, attr = target
        if attr is None:
            return (base, IMPORT_TIME) if base in self.mods else None
        if f"{base}.{attr}" in self.mods:
            return (f"{base}.{attr}", IMPORT_TIME)
        return self._resolve(base, attr, (*seen, (qual, name)))

    def _edges(self, node: Definition) -> set[Definition]:
        qual, name = node
        body = self._body(qual, name)
        at_import = name == IMPORT_TIME
        # Import-time code runs only what it calls; a name it merely mentions
        # (a default, a registry entry, a dependency marker) does not run then.
        called = {
            id(call.func)
            for stmt in body
            for call in ast.walk(stmt)
            if isinstance(call, ast.Call)
        }
        out: set[Definition] = {(qual, IMPORT_TIME)}
        for stmt in body:
            for sub in _running(stmt):
                hit: Definition | None = None
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    for alias in sub.names:
                        if isinstance(sub, ast.Import) and not alias.asname:
                            found = (
                                (alias.name, IMPORT_TIME)
                                if alias.name in self.mods
                                else None
                            )
                        else:
                            found = self._resolve(qual, alias.asname or alias.name)
                        if found:
                            out.add((found[0], IMPORT_TIME) if at_import else found)
                    continue
                if at_import and id(sub) not in called:
                    continue
                if isinstance(sub, ast.Name):
                    hit = self._resolve(qual, sub.id)
                elif isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                    owner = self._resolve(qual, sub.value.id)
                    if owner and owner[1] == IMPORT_TIME and owner[0] != qual:
                        hit = self._resolve(owner[0], sub.attr)
                if hit:
                    out.add(hit)
        return out
