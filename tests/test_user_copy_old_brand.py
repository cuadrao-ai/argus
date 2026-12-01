"""No text the API hands to a person names the old brand."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

from argus.domain.brand import BRAND_NAME

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
OLD_NAME = re.compile(r"\bArgus\b")

# Files whose strings keep the old name, with the reason. Paths are under src/.
KEPT_FILES = {
    "argus/agent_runtime/recovery_messages.py": "retired investing chat reply",
    "argus/api/naming.py": "model-facing prompt",
    "argus/domain/access_approval_email.py": "investing welcome email, needs new copy",
    "argus/domain/calculations/answer_request.py": "model-facing field description",
    "argus/domain/calculations/discounted_cash_flow.py": "model-facing tool rule",
    "argus/domain/calculations/expense_ratio.py": "model-facing tool rule",
    "argus/domain/public_excerpts.py": "retired investing share refusal",
    "argus/domain/research/answer_contract.py": "model-facing field description",
    "argus/domain/research/config.py": "model-facing prompt",
    "argus/domain/strategy_capabilities.py": "retired investing strategy registry",
}

# Single strings that stay in a file whose other strings may not name it.
KEPT_STRINGS = {
    ("argus/api/main.py", "Argus Alpha API"): "OpenAPI document title",
    (
        "argus/api/personalization_memory_index.py",
        "Mem0 extraction is disabled; Argus owns memory extraction "
        "through its own task registry and storage through user "
        "confirmation.",
    ): "internal assertion, never returned",
}


def _unread_strings(tree: ast.Module) -> set[int]:
    """Docstrings and log lines, which no person reads in the product."""

    unread: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                unread.add(id(first.value))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "logger"
        ):
            unread.update(id(part) for part in ast.walk(node))
    return unread


def _old_name_strings() -> Iterator[tuple[str, int, str]]:
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        unread = _unread_strings(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in unread
                and OLD_NAME.search(node.value)
            ):
                yield path.relative_to(SRC).as_posix(), node.lineno, node.value


def test_no_user_reachable_string_names_the_old_brand() -> None:
    found = list(_old_name_strings())

    unexpected = [
        f"src/{path}:{line}: {text!r}"
        for path, line, text in found
        if path not in KEPT_FILES and (path, text) not in KEPT_STRINGS
    ]
    assert unexpected == []


def test_every_kept_old_brand_entry_still_holds_the_name() -> None:
    found = list(_old_name_strings())

    assert set(KEPT_FILES) == {path for path, _, _ in found if path in KEPT_FILES}
    assert set(KEPT_STRINGS) == {
        (path, text) for path, _, text in found if (path, text) in KEPT_STRINGS
    }


def test_the_api_reads_the_brand_name_from_the_shared_file() -> None:
    shared = json.loads(
        (ROOT / "shared" / "cuadrao_shared" / "brand.json").read_text(encoding="utf-8")
    )

    assert BRAND_NAME == shared["name"]
