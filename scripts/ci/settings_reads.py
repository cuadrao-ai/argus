from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

_SETTING = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SKIP = frozenset({
    "CI", "HOME", "LANG", "LC_ALL", "LOGNAME", "NODE_ENV", "PATH", "PWD",
    "PYTHONHOME", "PYTHONPATH", "SHELL", "TEMP", "TERM", "TMP", "TMPDIR",
    "USER", "VIRTUAL_ENV", "NAME",
})
_HELPERS = frozenset({"setting_aliases", "setting_value", "setting_names"})
_NEXT = re.compile(r"""process\.env(?:\.|(?:\[[ \t]*["']))(NEXT_PUBLIC_[A-Z0-9_]+)""")
_SERVER_ENV = re.compile(
    r"""(?:process\.env|(?<![\w.])env)\.([A-Z][A-Z0-9_]*)"""
)
_SERVER_ROOTS = frozenset({"app", "server", "lib"})
_WEB_SKIP = {"node_modules", ".next", "coverage", "__tests__", "e2e", "dist"}

@dataclass(frozen=True)
class SettingsReads:
    application: frozenset[str]
    scripts: frozenset[str]


def read_settings(root: Path) -> SettingsReads:
    """Separate application reads from operator reads in the script tree."""
    return _Reader(root).load()


def _keep(name: str) -> bool:
    return bool(_SETTING.fullmatch(name)) and name not in _SKIP


class _Reader:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.names: set[str] = set()
        self.mods: dict[str, ast.Module] = {}
        self.binds: dict[str, dict[str, object]] = {}
        self.imports: dict[str, dict[str, tuple[str, str | None]]] = {}
        self.wrapper_cache: dict[str, dict[str, tuple[int, ...]]] = {}

    def load(self) -> SettingsReads:
        script_modules: set[str] = set()
        for folder, namespace in (("src", ""), ("scripts", "scripts.")):
            base = self.root / folder
            for path in sorted(base.rglob("*.py")):
                relative = path.relative_to(base)
                if {"__pycache__", "tests", "fixtures"} & set(relative.parts):
                    continue
                if path.name.startswith("test_") or path.name == "conftest.py":
                    continue
                qual = namespace + ".".join(relative.with_suffix("").parts)
                qual = qual.removesuffix(".__init__")
                if folder == "scripts":
                    script_modules.add(qual)
                tree = ast.parse(path.read_text(encoding="utf-8"))
                self.mods[qual] = tree
                self.imports[qual] = {}
                self.binds[qual] = {}
                self._imports(qual, tree)
        for _ in range(6):
            for qual, tree in self.mods.items():
                self._pull(qual)
                self._module_binds(qual, tree)
        for qual, tree in self.mods.items():
            if qual not in script_modules:
                self._walk(tree.body, dict(self.binds[qual]), qual)
        self._web()
        application = frozenset(self.names)
        self.names.clear()
        for qual, tree in self.mods.items():
            if qual in script_modules:
                self._walk(tree.body, dict(self.binds[qual]), qual)
        return SettingsReads(application=application, scripts=frozenset(self.names))

    def _imports(self, qual: str, tree: ast.Module) -> None:
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                base = self._from(qual, node.level, node.module)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    self.imports[qual][local] = (base, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    self.imports[qual][local] = (alias.name if alias.asname else local, None)

    def _from(self, qual: str, level: int, module: str | None) -> str:
        if level == 0:
            return module or ""
        base = qual.split(".")[:-level]
        return ".".join([*base, *module.split(".")]) if module else ".".join(base)

    def _pull(self, qual: str) -> None:
        for local, (target, attr) in self.imports[qual].items():
            child = f"{target}.{attr}" if attr else target
            if child in self.mods:
                self.binds[qual][local] = ("mod", child)
            elif attr and attr in self.binds.get(target, {}):
                self.binds[qual][local] = self.binds[target][attr]

    def _module_binds(self, qual: str, tree: ast.Module) -> None:
        scope = self.binds[qual]
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign):
                value = self._eval(stmt.value, scope, qual)
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and value is not None:
                        scope[target.id] = value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if stmt.value is not None:
                    value = self._eval(stmt.value, scope, qual)
                    if value is not None:
                        scope[stmt.target.id] = value
            elif isinstance(stmt, ast.ClassDef) and any(
                isinstance(base, ast.Name) and base.id == "Enum" for base in stmt.bases
            ):
                values = [
                    item.value.value
                    for item in stmt.body
                    if isinstance(item, ast.Assign)
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                ]
                if values:
                    scope[stmt.name] = ("enum", frozenset(values))

    def _walk(self, body: list[ast.stmt], scope: dict[str, object], qual: str) -> None:
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local = dict(scope)
                for arg in [*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs]:
                    values = self._literal(arg.annotation, scope, qual) if arg.annotation else None
                    if values:
                        local[arg.arg] = ("strs", values)
                self._walk(stmt.body, local, qual)
            elif isinstance(stmt, ast.ClassDef):
                self._settings(stmt, scope, qual)
                self._walk(stmt.body, dict(scope), qual)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                self._bind_loop(stmt.target, stmt.iter, scope, qual)
                self._walk(stmt.body, scope, qual)
            elif isinstance(stmt, ast.If):
                self._expr(stmt.test, scope, qual)
                self._walk(stmt.body, dict(scope), qual)
                self._walk(stmt.orelse, dict(scope), qual)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
                value = self._eval(stmt.value, scope, qual)
                self._expr(stmt.value, scope, qual)
                target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
                if isinstance(target, ast.Name) and value is not None:
                    scope[target.id] = value
            elif isinstance(stmt, ast.Expr):
                self._expr(stmt.value, scope, qual)
            else:
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, ast.stmt):
                        self._walk([child], scope, qual)
                    elif isinstance(child, ast.expr):
                        self._expr(child, scope, qual)

    def _settings(self, cls: ast.ClassDef, scope: dict[str, object], qual: str) -> None:
        if not any(isinstance(base, ast.Name) and base.id == "BaseSettings" for base in cls.bases):
            return
        prefix = ""
        for stmt in cls.body:
            value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
            names = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
            if any(isinstance(item, ast.Name) and item.id == "model_config" for item in names) and isinstance(value, ast.Call):
                for keyword in value.keywords:
                    if keyword.arg == "env_prefix" and isinstance(keyword.value, ast.Constant):
                        prefix = str(keyword.value.value)
        for stmt in cls.body:
            if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
                continue
            alias = None
            if isinstance(stmt.value, ast.Call):
                alias = next((kw.value for kw in stmt.value.keywords if kw.arg == "validation_alias"), None)
            if alias is not None:
                self._add(self._eval(alias, scope, qual))
            else:
                self._add_name(f"{prefix}{stmt.target.id.upper()}")

    def _expr(self, node: ast.expr, scope: dict[str, object], qual: str) -> None:
        if isinstance(node, ast.Call):
            self._call(node, scope, qual)
            self._expr(node.func, scope, qual)
            for arg in node.args:
                self._expr(arg, scope, qual)
            for keyword in node.keywords:
                self._expr(keyword.value, scope, qual)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            self._comp(node, scope, qual)
            return
        if isinstance(node, ast.Subscript) and self._environ(node.value):
            self._add(self._eval(node.slice, scope, qual))
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self._expr(child, scope, qual)

    def _comp(self, node: ast.expr, scope: dict[str, object], qual: str) -> None:
        local = dict(scope)
        generators = getattr(node, "generators", [])
        for gen in generators:
            self._expr(gen.iter, scope, qual)
            self._bind_loop(gen.target, gen.iter, local, qual)
            for test in gen.ifs:
                self._expr(test, local, qual)
        inner = [node.value] if isinstance(node, ast.DictComp) else [node.elt]
        if isinstance(node, ast.DictComp) and node.key is not None:
            inner.append(node.key)
        for item in inner:
            self._expr(item, local, qual)

    def _call(self, call: ast.Call, scope: dict[str, object], qual: str) -> None:
        name = call.func.id if isinstance(call.func, ast.Name) else None
        dotted = _attr_path(call.func)
        if dotted in {"os.getenv", "os.environ.get"} and call.args:
            timeouts = self._timeout_names(call.args[0], scope)
            if timeouts is not None:
                for item in timeouts:
                    self._add_name(item)
                return
            self._add(self._eval(call.args[0], scope, qual))
            return
        if self._helper(call.func, qual) and call.args:
            self._add(self._eval(call, scope, qual))
            return
        if name == "Field":
            for keyword in call.keywords:
                if keyword.arg == "validation_alias":
                    self._add(self._eval(keyword.value, scope, qual))
        elif name == "AliasChoices":
            for arg in call.args:
                self._add(self._eval(arg, scope, qual))
        elif name and name in self._wrappers(qual):
            for index in self._wrappers(qual)[name]:
                if index < len(call.args):
                    self._add(self._eval(call.args[index], scope, qual))

    def _helper(self, func: ast.AST, qual: str) -> bool:
        if not isinstance(func, ast.Name):
            return False
        target = self.imports[qual].get(func.id)
        if target and target[0] == "argus.settings_names" and target[1] in _HELPERS:
            return True
        return func.id in _HELPERS

    def _wrappers(self, qual: str) -> dict[str, tuple[int, ...]]:
        cached = self.wrapper_cache.get(qual)
        if cached is not None:
            return cached
        found: dict[str, tuple[int, ...]] = {}
        self.wrapper_cache[qual] = found
        for stmt in self.mods[qual].body:
            if not isinstance(stmt, ast.FunctionDef):
                continue
            params = [arg.arg for arg in [*stmt.args.posonlyargs, *stmt.args.args]]
            indexes = {
                params.index(node.args[0].id)
                for node in ast.walk(stmt)
                if isinstance(node, ast.Call)
                and _attr_path(node.func) in {"os.getenv", "os.environ.get"}
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id in params
            }
            if indexes:
                found[stmt.name] = tuple(sorted(indexes))
        for local, (target, attr) in self.imports[qual].items():
            if attr and target in self.mods:
                found_there = self._wrappers(target)
                if attr in found_there:
                    found[local] = found_there[attr]
        return found

    def _bind_loop(self, target: ast.expr, iterable: ast.expr, scope: dict[str, object], qual: str) -> None:
        if not isinstance(target, ast.Name):
            return
        value = self._eval(iterable, scope, qual)
        if value is None:
            return
        kind = value[0]
        if kind == "enum":
            scope[target.id] = value
        elif kind == "strs":
            scope[target.id] = value

    def _eval(self, node: ast.AST, scope: dict[str, object], qual: str):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return ("strs", frozenset({node.value}))
        if isinstance(node, ast.Name):
            return scope.get(node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            base = scope.get(node.value.id)
            if isinstance(base, tuple) and base[0] == "mod":
                return self.binds.get(base[1], {}).get(node.attr)
            if isinstance(base, tuple) and base[0] == "enum" and node.attr == "value":
                return ("strs", base[1])
            if isinstance(base, tuple) and base[0] == "map" and node.attr == "values":
                values: set[str] = set()
                for item in base[1].values():
                    values.update(item)
                return ("strs", frozenset(values))
        if isinstance(node, ast.JoinedStr):
            return self._joined(node, scope, qual)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            values: set[str] = set()
            enums: set[str] = set()
            for elt in node.elts:
                item = self._eval(elt, scope, qual)
                if not isinstance(item, tuple):
                    return None
                if item[0] == "strs":
                    values.update(item[1])
                elif item[0] == "enum":
                    enums.update(item[1])
                else:
                    return None
            return ("strs", frozenset(values), frozenset(enums)) if enums else ("strs", frozenset(values))
        if isinstance(node, ast.Dict):
            mapping: dict[str, frozenset[str]] = {}
            for key, value in zip(node.keys, node.values, strict=True):
                item = self._eval(value, scope, qual)
                if not isinstance(item, tuple):
                    return None
                if key is None and item[0] == "map":
                    mapping.update(item[1])
                    continue
                got = self._eval(key, scope, qual) if key is not None else None
                if not isinstance(got, tuple) or got[0] != "strs" or len(got[1]) != 1 or item[0] != "strs":
                    return None
                mapping[next(iter(got[1]))] = item[1]
            flat: set[str] = set()
            for item in mapping.values():
                flat.update(item)
            return ("map", mapping, frozenset(flat))
        if isinstance(node, ast.Subscript):
            literal = self._literal(node, scope, qual)
            if literal is not None:
                return ("strs", literal)
            container = self._eval(node.value, scope, qual)
            if isinstance(container, tuple) and container[0] == "map":
                key = self._eval(node.slice, scope, qual)
                if isinstance(key, tuple) and key[0] == "strs" and len(key[1]) == 1:
                    selected = next(iter(key[1]))
                    if selected in container[1]:
                        return ("strs", container[1][selected])
                values = set()
                for item in container[1].values():
                    values.update(item)
                return ("strs", frozenset(values))
        if isinstance(node, ast.Call):
            return self._eval_call(node, scope, qual)
        if isinstance(node, ast.Starred):
            return self._eval(node.value, scope, qual)
        return None

    def _joined(self, node: ast.JoinedStr, scope: dict[str, object], qual: str):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(("strs", frozenset({value.value})))
            elif isinstance(value, ast.FormattedValue):
                item = self._eval(value.value, scope, qual)
                if item is None:
                    return None
                parts.append(item)
            else:
                return None
        acc = {""}
        for part in parts:
            if not isinstance(part, tuple) or part[0] != "strs":
                return None
            acc = {left + right for left in acc for right in part[1]}
        return ("strs", frozenset(acc))

    def _timeout_names(self, node: ast.AST, scope: dict[str, object]) -> frozenset[str] | None:
        if not isinstance(node, ast.JoinedStr):
            return None
        task = scope.get("task")
        policy = scope.get("model_policy")
        if not isinstance(task, tuple) or task[0] != "strs":
            return None
        if not isinstance(policy, tuple) or policy[0] != "mod":
            return None
        canonical = self.binds.get(policy[1], {}).get("CANONICAL_TIMEOUT_TASKS")
        if not isinstance(canonical, tuple) or canonical[0] != "strs":
            return None
        return frozenset(
            f"{'CUADRAO' if item in canonical[1] else 'ARGUS'}_OPENROUTER_{item.upper()}_TIMEOUT_SECONDS"
            for item in task[1]
        )

    def _eval_call(self, call: ast.Call, scope: dict[str, object], qual: str):
        if self._helper(call.func, qual) and call.args:
            suffixes = self._eval(call.args[0], scope, qual)
            if isinstance(suffixes, tuple) and suffixes[0] == "strs":
                return (
                    "strs",
                    frozenset(
                        f"{prefix}{suffix}"
                        for suffix in suffixes[1]
                        for prefix in ("CUADRAO_", "ARGUS_")
                    ),
                )
        if isinstance(call.func, ast.Attribute) and call.func.attr in {"upper", "values", "get"}:
            base = self._eval(call.func.value, scope, qual)
            if call.func.attr == "upper" and isinstance(base, tuple) and base[0] == "strs":
                return ("strs", frozenset(item.upper() for item in base[1]))
            if call.func.attr == "values" and isinstance(base, tuple) and base[0] == "map":
                values: set[str] = set()
                for item in base[1].values():
                    values.update(item)
                return ("strs", frozenset(values))
            if call.func.attr == "get" and call.args and isinstance(base, tuple) and base[0] == "map":
                key = self._eval(call.args[0], scope, qual)
                if isinstance(key, tuple) and key[0] == "strs":
                    found: set[str] = set()
                    for item in key[1]:
                        found.update(base[1].get(item, ()))
                    return ("strs", frozenset(found))
        label = call.func.id if isinstance(call.func, ast.Name) else None
        if label in {"frozenset", "set", "tuple", "list"} and call.args:
            item = self._eval(call.args[0], scope, qual)
            if isinstance(item, tuple) and item[0] == "map" and label in {"tuple", "list"}:
                return ("strs", frozenset(item[1]))
            if isinstance(item, tuple) and item[0] == "strs":
                return item
            if isinstance(item, tuple) and item[0] == "map":
                return ("strs", item[2])
        if label == "dict.fromkeys" or (
            isinstance(call.func, ast.Attribute) and call.func.attr == "fromkeys"
        ):
            keys = self._eval(call.args[0], scope, qual) if call.args else None
            if isinstance(keys, tuple) and keys[0] == "strs":
                default = frozenset({""})
                if len(call.args) > 1:
                    got = self._eval(call.args[1], scope, qual)
                    if isinstance(got, tuple) and got[0] == "strs":
                        default = got[1]
                return ("map", {key: default for key in keys[1]}, keys[1])
        template = self._template(qual, label) if label else None
        if template and call.args:
            params, expr = template
            local = dict(scope)
            for param, arg in zip(params, call.args, strict=False):
                item = self._eval(arg, scope, qual)
                if not isinstance(item, tuple) or item[0] != "strs":
                    return None
                local[param] = item
            return self._eval(expr, local, qual)
        if label == "AliasChoices":
            values: set[str] = set()
            for arg in call.args:
                item = self._eval(arg, scope, qual)
                if not isinstance(item, tuple) or item[0] != "strs":
                    return None
                values.update(item[1])
            return ("strs", frozenset(values))
        return None

    def _template(self, qual: str, name: str):
        for stmt in self.mods[qual].body:
            if not isinstance(stmt, ast.FunctionDef) or stmt.name != name:
                continue
            body = [
                item
                for item in stmt.body
                if not (
                    isinstance(item, ast.Expr)
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                )
            ]
            if len(body) == 1 and isinstance(body[0], ast.Return) and isinstance(body[0].value, ast.JoinedStr):
                return tuple(arg.arg for arg in stmt.args.args), body[0].value
        return None

    def _literal(self, node: ast.AST | None, scope: dict[str, object], qual: str):
        if isinstance(node, ast.Name):
            found = scope.get(node.id) or self.binds[qual].get(node.id)
            if isinstance(found, tuple) and found[0] == "strs" and found[1]:
                return found[1]
        if isinstance(node, ast.Constant) and node.value is None:
            return frozenset()
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            left = self._literal(node.left, scope, qual)
            right = self._literal(node.right, scope, qual)
            if left is None and right is None:
                return None
            return frozenset(left or ()) | frozenset(right or ())
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "Literal":
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            values = {elt.value for elt in elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
            return frozenset(values) if len(values) == len(elts) else None
        return None

    def _add(self, value: object) -> None:
        if not isinstance(value, tuple) or value[0] not in {"strs", "enum"}:
            return
        payload = value[1]
        if value[0] == "strs" and len(value) == 3:
            payload = value[1] | value[2]
        for name in payload:
            self._add_name(name)

    def _add_name(self, name: str) -> None:
        if _keep(name):
            self.names.add(name)

    def _environ(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
        )

    def _web(self) -> None:
        web = self.root / "web"
        if not web.is_dir():
            return
        for path in web.rglob("*"):
            if path.suffix not in {".ts", ".tsx", ".js", ".mjs"}:
                continue
            if any(part in _WEB_SKIP for part in path.parts):
                continue
            if ".test." in path.name or ".spec." in path.name:
                continue
            text = path.read_text(encoding="utf-8")
            for match in _NEXT.finditer(text):
                self._add_name(match.group(1))
            rel = path.relative_to(web)
            if rel.parts and rel.parts[0] in _SERVER_ROOTS:
                for match in _SERVER_ENV.finditer(text):
                    self._add_name(match.group(1))


def _attr_path(node: ast.AST) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))
