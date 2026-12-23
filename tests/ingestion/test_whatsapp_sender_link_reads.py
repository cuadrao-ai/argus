"""Every read of a sender link follows the open-account rule, or is named here."""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULE = "WORKING_LINK"
LINK_READ = re.compile(r"\b(?:from|join)\s+(?:public\.)?whatsapp_sender_links\b", re.IGNORECASE)

OWED = "a reply already owed for an accepted file"
REFUSAL = "tells an ended link from a closed account, then asks for the eligible Businesses"
REVISIT = "decides when to look at a waiting file again, with the account rule beside it"
HISTORY = "tells who sent a file, and lets no file in"
WHATSAPP = "src/argus/domain/ingestion/whatsapp"
WITHOUT_THE_RULE = {
    (f"{WHATSAPP}/reply_groups_postgres.py", "PostgresReplyGroups._enroll"): OWED,
    (f"{WHATSAPP}/reply_groups_postgres.py", "PostgresReplyGroups.claim"): OWED,
    (f"{WHATSAPP}/reply_groups_postgres.py", "PostgresReplyGroups.authorized"): OWED,
    (f"{WHATSAPP}/reply_groups_postgres.py", "PostgresReplyGroups._finish_on"): OWED,
    (f"{WHATSAPP}/reactions.py", "PostgresReactions.claim"): OWED,
    (f"{WHATSAPP}/reactions.py", "PostgresReactions.expire"): OWED,
    (f"{WHATSAPP}/store_postgres.py", "PostgresWhatsAppStore.held_read_refusal"): REFUSAL,
    (f"{WHATSAPP}/held.py", "PostgresHeldFiles.recheck_versions"): REVISIT,
    ("src/argus/domain/business/sent_by.py", "receipt_senders"): HISTORY,
}


def _reads(tree: ast.Module) -> list[tuple[str, bool]]:
    """Each statement that reads the links: where it is, and whether it has the rule."""

    found: list[tuple[str, bool]] = []

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            scope = (*scope, node.name)
        if isinstance(node, ast.Constant | ast.JoinedStr):
            text = "".join(
                part.value
                for part in ast.walk(node)
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
            ruled = any(
                isinstance(part, ast.Name) and part.id == RULE for part in ast.walk(node)
            )
            found.extend([(".".join(scope), ruled)] * len(LINK_READ.findall(text)))
            return
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree, ())
    return found


def test_a_read_of_a_sender_link_follows_the_rule_or_is_named() -> None:
    ruled, unruled = Counter(), Counter()
    for folder in ("src/argus", "workflows", "scripts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "whatsapp_sender_links" not in source:
                continue
            for where, has_rule in _reads(ast.parse(source)):
                (ruled if has_rule else unruled)[
                    (path.relative_to(ROOT).as_posix(), where)
                ] += 1

    assert unruled == Counter(dict.fromkeys(WITHOUT_THE_RULE, 1))
    assert ruled


def test_the_guard_sees_a_read_with_and_without_the_rule() -> None:
    source = """
class Store:
    def plain(self, db):
        db.execute("select 1 from public.whatsapp_sender_links l"
                   " where l.status='active'")

    def follows(self, db):
        db.execute("select 1 from public.whatsapp_sender_links l"
                   f" where {WORKING_LINK}")

    def ends(self, db):
        db.execute("update public.whatsapp_sender_links set status='revoked'")
"""
    assert _reads(ast.parse(source)) == [("Store.plain", False), ("Store.follows", True)]
