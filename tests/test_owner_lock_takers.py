"""Who takes the Business owner lock. Only a save takes it, so every function
that does is named here with what it saves. A read is not one of them
(``reading``): a new name here needs a save of its own."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from argus.domain.business import transactions
from argus.domain.ingestion.reconcile.store_postgres import PostgresImportStore

ROOT = Path(__file__).parents[1]
OWNER = "argus.domain.business.transactions"
KEY = "financial_import:"

#: Each function that calls ``lock_owner``, and what it saves.
TAKERS = {
    "src/argus/domain/business/transactions.py::transaction_as": "every Business write",
    "src/argus/domain/business/transactions.py::capture_transaction": "a capture's records",
    "src/argus/domain/business/export.py::_export_snapshot": "the freeze an export checks its read against",
    "src/argus/domain/business/month_close_store.py::_session": "a month close's prepare",
    "src/argus/domain/business/bank/movements_store.py::bank_session": "a bank movement write",
    "src/argus/domain/business/actions/document_purge.py::DocumentExpiry._purge": "the purge of a deleted document",
    "src/argus/domain/ingestion/documents/service.py::DocumentsService._adopt_locked": "an upload adopting a stored file",
    "src/argus/domain/ingestion/whatsapp/held.py::PostgresHeldFiles.hold": "a held file's row",
    "src/argus/domain/ingestion/whatsapp/held.py::PostgresHeldFiles.assignment": "a held file's assignment",
    "src/argus/domain/ingestion/whatsapp/held.py::PostgresHeldFiles.assigning": "a held file's assignment",
    "src/argus/domain/ingestion/whatsapp/held.py::PostgresHeldFiles.landing": "an assigned file's landing",
    "src/argus/domain/ingestion/whatsapp/held.py::PostgresHeldFiles.charge": "a held read's charge",
    "src/argus/domain/ingestion/whatsapp/held.py::finish_failed_write": "a held read's failed end",
    "src/argus/domain/ingestion/whatsapp/landing.py::assign": "a held file staged in its Business",
    "src/argus/domain/ingestion/whatsapp/landing.py::_staged": "a landing's Business file",
    "src/argus/domain/ingestion/whatsapp/store_postgres.py::PostgresWhatsAppStore.settle": "a captured message's publication",
    "src/argus/domain/ingestion/whatsapp/store_postgres.py::PostgresWhatsAppStore.issue_code": "a link code",
    "workflows/held_recheck.py::HeldRecheck._sender": "a held file's recheck",
    "workflows/read_resume.py::ReadResume._resume_held": "a held read's resume",
}
#: The two places that spell the lock's key: its owner, and the Personal
#: import store's transaction, which only ever takes it alone.
SPELLED = {
    "src/argus/domain/business/transactions.py::lock_owner",
    "src/argus/domain/ingestion/reconcile/store_postgres.py::PostgresImportStore.transaction",
}


def _found() -> tuple[set[str], set[str]]:
    """Every function that calls the owner's ``lock_owner``, and every one
    that spells the lock's key."""

    callers: set[str] = set()
    spelled: set[str] = set()
    for folder in ("src/argus", "workflows"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            text = path.read_text()
            if "lock_owner" not in text and KEY not in text:
                continue
            tree = ast.parse(text)
            name = path.relative_to(ROOT).as_posix()
            _visit(tree, [], name, _calls(tree, name), callers, spelled)
    return callers, spelled


def _imported(node: ast.ImportFrom, name: str) -> str:
    """The module an import in the file ``name`` reads from, in full."""

    if not node.level:
        return node.module or ""
    package = name.removeprefix("src/").removesuffix(".py").split("/")[: -node.level]
    return ".".join([*package, *filter(None, [node.module])])


def _calls(tree: ast.AST, name: str) -> set[str]:
    """What the file ``name`` calls the owner's ``lock_owner``: its own name,
    another name it was imported under, or a name of its module."""

    known = {"lock_owner"} if name.endswith("business/transactions.py") else set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _imported(node, name)
            for alias in node.names:
                bound = alias.asname or alias.name
                if module == OWNER and alias.name == "lock_owner":
                    known.add(bound)
                elif f"{module}.{alias.name}" == OWNER:
                    known.add(f"{bound}.lock_owner")
        elif isinstance(node, ast.Import):
            known.update(
                f"{alias.asname or alias.name}.lock_owner"
                for alias in node.names
                if alias.name == OWNER
            )
    return known


def _visit(
    node: ast.AST, inside: list[str], name: str, calls: set[str], callers: set[str], spelled: set[str]
) -> None:
    named = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    if named:
        inside = [*inside, node.name]
    where = f"{name}::{'.'.join(inside)}"
    if isinstance(node, ast.Call) and ast.unparse(node.func) in calls:
        callers.add(where)
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and KEY in node.value:
        spelled.add(where)
    for child in ast.iter_child_nodes(node):
        _visit(child, inside, name, calls, callers, spelled)


def _callers_in(name: str, source: str) -> set[str]:
    tree = ast.parse(source)
    callers: set[str] = set()
    _visit(tree, [], name, _calls(tree, name), callers, set())
    return callers


HERE = "src/argus/domain/business/new.py"
BELOW = "src/argus/domain/business/actions/new.py"


@pytest.mark.parametrize(
    ("name", "imported", "called"),
    [
        (HERE, f"from {OWNER} import lock_owner", "lock_owner"),
        (HERE, f"from {OWNER} import lock_owner as held", "held"),
        (HERE, "from argus.domain.business import transactions", "transactions.lock_owner"),
        (HERE, "from argus.domain.business import transactions as owner", "owner.lock_owner"),
        (HERE, f"import {OWNER}", f"{OWNER}.lock_owner"),
        (HERE, "from .transactions import lock_owner", "lock_owner"),
        (HERE, "from . import transactions", "transactions.lock_owner"),
        (BELOW, "from ..transactions import lock_owner", "lock_owner"),
    ],
    ids=["name", "alias", "module", "module alias", "dotted", "sibling", "package", "parent"],
)
def test_a_call_is_found_however_it_is_imported(name: str, imported: str, called: str) -> None:
    assert _callers_in(name, f"{imported}\ndef f(c): {called}(c, 'o')") == {f"{name}::f"}


def test_another_lock_of_the_same_name_is_not_this_one() -> None:
    source = "from argus.domain.recording.asset_postgres import lock_owner\ndef f(c): lock_owner(c, 'o')"
    assert not _callers_in(HERE, source)


def test_only_these_functions_take_the_owner_lock() -> None:
    callers, spelled = _found()
    assert callers == set(TAKERS)
    assert spelled == SPELLED


def test_a_read_is_not_among_them() -> None:
    callers, _ = _found()
    assert not {where for where in callers if where.endswith(("::reading", "::shared_reading"))}
    for opener in (transactions.reading, transactions.shared_reading):
        assert "lock_owner" not in inspect.getsource(opener)


def test_nobody_shares_the_owner_lock() -> None:
    """It has one mode. A shared holder would be a read that makes a write wait."""

    for taker in (transactions.lock_owner, PostgresImportStore.transaction):
        assert "lock_shared" not in inspect.getsource(taker)
    assert list(inspect.signature(transactions.lock_owner).parameters) == [
        "connection",
        "owner_id",
    ]
