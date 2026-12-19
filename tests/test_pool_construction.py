"""Every database connection is built where the transaction-pooler rules live.

A transaction pooler lends each transaction a different server connection, so
psycopg must never prepare a statement, and every pool is sized by its budget.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from argus.domain.connection_budget import KEEPALIVES, PoolBudget
from argus.domain.db_timing import (
    CappedReadPool,
    TimedConnectionPool,
    connect,
    connect_document_listener,
)

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("src", "workflows")
GATE = Path("src/argus/domain/db_timing.py")
BUDGET = Path("src/argus/domain/connection_budget.py")
RAW_CONSTRUCTORS = {
    "psycopg.connect",
    "psycopg.Connection.connect",
    "psycopg.AsyncConnection.connect",
    "psycopg_pool.ConnectionPool",
    "psycopg_pool.AsyncConnectionPool",
    "psycopg_pool.NullConnectionPool",
    "psycopg_pool.AsyncNullConnectionPool",
}
POOL_NUMBERS = {"min_size", "max_size", "max_lifetime", "max_idle"}


def _sources() -> list[Path]:
    return sorted(
        path.relative_to(ROOT)
        for folder in SCANNED
        for path in (ROOT / folder).rglob("*.py")
    )


def _imported_names(tree: ast.AST) -> dict[str, str]:
    """Local name to the dotted psycopg or psycopg_pool name it stands for."""

    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in {"psycopg", "psycopg_pool"}:
                    names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in {"psycopg", "psycopg_pool"}:
                module = node.module.split(".")[0]
                for alias in node.names:
                    names[alias.asname or alias.name] = f"{module}.{alias.name}"
    return names


def _dotted(node: ast.expr, names: dict[str, str]) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in names:
        return None
    return ".".join([names[node.id], *reversed(parts)])


def _calls(path: Path) -> list[tuple[int, str, ast.Call]]:
    tree = ast.parse((ROOT / path).read_text(), filename=str(path))
    names = _imported_names(tree)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            dotted = _dotted(node.func, names)
            if dotted is not None:
                found.append((node.lineno, dotted, node))
            elif isinstance(node.func, ast.Name):
                found.append((node.lineno, node.func.id, node))
    return found


def test_only_the_gate_opens_a_raw_connection_or_pool() -> None:
    offenders = [
        f"{path}:{line} {name}"
        for path in _sources()
        if path != GATE
        for line, name, _ in _calls(path)
        if name in RAW_CONSTRUCTORS
    ]

    assert offenders == []


def test_only_the_budget_holds_pool_numbers() -> None:
    offenders = [
        f"{path}:{line} {name}"
        for path in _sources()
        if path not in {GATE, BUDGET}
        for line, name, call in _calls(path)
        if name == "PoolBudget"
        or {keyword.arg for keyword in call.keywords} & POOL_NUMBERS
    ]

    assert offenders == []


@pytest.mark.parametrize("asked", [{}, {"prepare_threshold": 5}, {"keepalives": 0}])
def test_a_pool_never_prepares_and_always_keeps_alive(asked: dict[str, int]) -> None:
    pool = TimedConnectionPool(
        "postgresql://unused.invalid/none",
        PoolBudget("probe", 0, 1, timeout=1.0, connect_timeout=1),
        kwargs={"application_name": "probe", **asked},
        open=False,
    )

    assert pool.kwargs == {
        "application_name": "probe",
        "prepare_threshold": None,
        **KEEPALIVES,
        "connect_timeout": 1,
    }
    assert (pool.min_size, pool.max_size, pool.timeout, pool.name) == (0, 1, 1.0, "probe")


def test_a_capped_read_pool_is_a_pool_under_the_same_rules() -> None:
    assert issubclass(CappedReadPool, TimedConnectionPool)


def test_a_single_connection_never_prepares(monkeypatch: pytest.MonkeyPatch) -> None:
    from psycopg import Connection

    seen: dict[str, object] = {}
    monkeypatch.setattr(
        Connection, "connect", classmethod(lambda cls, conninfo, **kw: seen.update(kw))
    )

    connect("postgresql://unused.invalid/none", prepare_threshold=5, autocommit=True)

    assert seen == {"autocommit": True, "prepare_threshold": None, **KEEPALIVES}


@pytest.mark.asyncio
@pytest.mark.parametrize("port", ["6543", "06543", "6543,5432"])
async def test_the_listener_connector_rejects_transaction_pool_ports(port):
    with pytest.raises(ValueError, match="direct or session"):
        await connect_document_listener(f"host=example.test port={port} dbname=probe")
