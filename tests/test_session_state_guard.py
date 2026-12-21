"""App SQL keeps no session state, so a transaction pooler can share server connections.

Behind a transaction pooler the next transaction on a client connection can run
on another server connection, and the server connection goes to another client.
Session state would be lost on one and leak into the other.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from argus.domain.ingestion.documents.wake import CHANNEL

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("src", "workflows")
DOCUMENT_LISTEN = (
    "src/argus/domain/ingestion/documents/wake.py",
    "LISTEN cuadrao_document_jobs",
)
#: Where a transaction tells the document worker that it queued work.
DOCUMENT_NOTIFY = (
    "src/argus/domain/ingestion/whatsapp/held.py",
    "src/argus/domain/ingestion/whatsapp/landing.py",
    "src/argus/domain/ingestion/whatsapp/reactions.py",
    "src/argus/domain/ingestion/whatsapp/store_postgres.py",
)
#: The wake carries no data and leaves at commit, so it keeps no session state.
_WAKE = "pg_notify(%s,'')"

# A statement starts the string or follows a semicolon.
_START = r"(?:\A|;)\s*"
SESSION_STATE = {
    "session SET (use SET LOCAL)": re.compile(
        _START + r"set\s+(?!local\b|transaction\b|constraints\b)"
        r"(?:session\s+)?(?:role\b|time\s+zone\b|[a-z_][a-z0-9_.]*\s*(?:=|\bto\b))",
        re.IGNORECASE,
    ),
    "RESET": re.compile(
        _START + r"reset\s+(?:all|[a-z_][a-z0-9_.]*)\s*(?:;|\Z)", re.IGNORECASE
    ),
    "session advisory lock (use pg_advisory_xact_lock)": re.compile(
        r"pg_(?:try_)?advisory_(?:lock|unlock)(?:_shared|_all)?\s*\(", re.IGNORECASE
    ),
    "LISTEN, UNLISTEN or NOTIFY": re.compile(
        _START + r"(?:listen|unlisten|notify)\s+[a-z_*]|pg_notify\s*\(", re.IGNORECASE
    ),
    "temporary table": re.compile(
        r"create\s+(?:(?:global|local)\s+)?temp(?:orary)?\s+table", re.IGNORECASE
    ),
    "cursor held past its transaction": re.compile(r"\bwith\s+hold\b", re.IGNORECASE),
    "PREPARE or DEALLOCATE": re.compile(
        _START + r"(?:prepare\s+[a-z_][a-z0-9_]*\s*(?:\(|as\b)|deallocate\s+[a-z_])",
        re.IGNORECASE,
    ),
}
_SET_CONFIG = re.compile(r"set_config\s*\(", re.IGNORECASE)


def _strings(source: str) -> list[tuple[int, str]]:
    """Every string literal except docstrings, with f-string parts joined."""

    tree = ast.parse(source)
    docstrings = {
        id(body[0].value)
        for node in ast.walk(tree)
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        )
        and (body := node.body)
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
    }
    parts = {
        id(part)
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr)
        for part in node.values
    }
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(
                part.value if isinstance(part, ast.Constant) else "_"
                for part in node.values
            )
            found.append((node.lineno, text))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings | parts
        ):
            found.append((node.lineno, node.value))
    return found


def _session_set_configs(text: str) -> list[str]:
    """set_config calls whose third argument is not the literal true."""

    wrong = []
    for match in _SET_CONFIG.finditer(text):
        depth, start = 1, match.end()
        for end in range(start, len(text)):
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            if depth == 0:
                break
        else:
            continue
        arguments = _top_level_split(text[start:end])
        if len(arguments) != 3 or arguments[2].strip().lower() != "true":
            wrong.append(text[match.start() : end + 1])
    return wrong


def _top_level_split(arguments: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for char in arguments:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    return [*parts, current]


def _offenders(label: str, source: str) -> list[str]:
    found = []
    for line, text in _strings(source):
        if (label, text) == DOCUMENT_LISTEN:
            continue  # This one statement cannot run on the transaction pool.
        if label in DOCUMENT_NOTIFY:
            text = text.replace(_WAKE, "")
        found += [
            f"{label}:{line} {rule}"
            for rule, pattern in SESSION_STATE.items()
            if pattern.search(text)
        ]
        found += [f"{label}:{line} {call}" for call in _session_set_configs(text)]
    return found


def _probes(sql: str) -> list[str]:
    """The SQL as a plain literal and as an f-string, where braces are fields."""

    plain = sql.replace("{name}", "x").replace("{table}", "t")
    return [f"QUERY = {plain!r}\n", f"name = table = 'x'\nQUERY = f{sql!r}\n"]


def test_app_sql_keeps_no_session_state() -> None:
    sources = sorted(path for folder in SCANNED for path in (ROOT / folder).rglob("*.py"))

    assert [
        offender
        for path in sources
        for offender in _offenders(str(path.relative_to(ROOT)), path.read_text())
    ] == []


@pytest.mark.parametrize(
    "sql",
    [
        "set statement_timeout = '5s'",
        "SET search_path TO public",
        "select 1; set session lock_timeout = 1000",
        "select 1; set {name} = 2",
        "set role service_role",
        "reset statement_timeout",
        "select set_config('statement_timeout', '2000', false)",
        "select set_config('request.jwt.claims', json_build_object('sub', %s)::text, %s)",
        "select pg_advisory_lock(hashtext(%s))",
        "select pg_try_advisory_lock(1)",
        "listen documents",
        "select pg_notify('documents', %s)",
        "create temp table scratch (id int)",
        "declare c cursor with hold for select 1",
        "prepare reader as select 1",
    ],
)
def test_the_guard_catches_session_state(sql: str) -> None:
    assert all(_offenders("probe", source) for source in _probes(sql))


@pytest.mark.parametrize(
    "sql",
    [
        "set local statement_timeout = '60s'",
        "set local lock_timeout='5s'; set local statement_timeout='60s'",
        "set transaction isolation level repeatable read",
        "set constraints all deferred",
        "update public.drafts set status = %s where id = %s",
        "update {table} set failures=%s",
        "select set_config('statement_timeout', %s, true)",
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        "Set the RNC before you export.",
        "Prepare or revise a sourced activity draft without recording money.",
        "reset reconciliation requires the owner sentinel",
        "insert into t (a) values (%s)\non conflict (a) do update\nset a = excluded.a",
    ],
)
def test_the_guard_lets_transaction_scoped_sql_through(sql: str) -> None:
    assert [_offenders("probe", source) for source in _probes(sql)] == [[], []]


def test_the_listener_exception_allows_only_the_dedicated_listen() -> None:
    path, statement = DOCUMENT_LISTEN
    assert not _offenders(path, f"SQL = {statement!r}")
    assert _offenders("src/other.py", f"SQL = {statement!r}")
    assert _offenders(path, f"SQL = {statement + '; LISTEN other'!r}")
    send = "select pg_notify('cuadrao_document_jobs', '')"
    assert _offenders(path, f"SQL = {send!r}")
    assert statement == f"LISTEN {CHANNEL}"


def test_the_sender_exception_allows_only_the_wake_with_no_data() -> None:
    wake = f"select {_WAKE}"
    for path in DOCUMENT_NOTIFY:
        assert not _offenders(path, f"SQL = {wake!r}")
        assert _offenders(path, "SQL = \"select pg_notify(%s,%s)\"")
        assert _offenders(path, "SQL = \"select pg_notify('other','')\"")
        assert _offenders(path, "SQL = 'notify cuadrao_document_jobs'")
    assert _offenders("src/other.py", f"SQL = {wake!r}")
