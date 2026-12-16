"""A person's notice topic has one name: shared/cuadrao_shared/notice_topic.json (#2913).

The database sends each nudge to that prefix joined to the person's id, and
the web joins the same name. A migration cannot import the shared file, so
this test reads every topic the migrations send to or let a person hear.
"""

from __future__ import annotations

import json
import re
from importlib.resources import files
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase" / "migrations"
PREFIX = json.loads(
    files("cuadrao_shared").joinpath("notice_topic.json").read_text("utf-8")
)["prefix"]
# A call of the push send. The quoted signature in a `to_regprocedure` lookup is not a call.
CALL = re.compile(r"(?<!')\brealtime\.send\s*\(", re.I)
# The quoted name a statement joins to an id: the topic of a send, or of a listening rule.
SENT = re.compile(CALL.pattern + r"[^;]*?'([^']*)'\s*\|\|", re.I)
HEARD = re.compile(r"\btopic\s*=\s*'([^']*)'\s*\|\|", re.I)


def topics(sql: str) -> tuple[list[str], list[str]]:
    return SENT.findall(sql), HEARD.findall(sql)


def test_a_send_and_a_listening_rule_are_read_by_their_topic() -> None:
    sent, heard = topics(
        "if to_regprocedure('realtime.send(jsonb,text,text,boolean)') is null then"
        " return null; end if;\n"
        "perform realtime.send('{}'::jsonb, 'changed', 'files:' || v_person::text, true);\n"
        "create policy own on realtime.messages for select to authenticated using"
        " (extension = 'broadcast' and topic = 'rooms:' || (select auth.uid())::text);"
    )

    assert (sent, heard) == (["files:"], ["rooms:"])


def test_every_migration_sends_and_listens_on_the_shared_topic() -> None:
    unread, named = [], set()
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = path.read_text("utf-8")
        sent, heard = topics(sql)
        if len(sent) != len(CALL.findall(sql)):
            unread.append(path.name)
        named.update((path.name, topic) for topic in (*sent, *heard))

    assert unread == []
    assert {(name, topic) for name, topic in named if topic != PREFIX} == set()
