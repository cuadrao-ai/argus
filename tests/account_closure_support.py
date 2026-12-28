"""Closes a synthetic person's account by one fact, then opens it again."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from tests.test_financial_accounts_postgres import DSN

#: By fact of ``ACCOUNT_CLOSED_BY``: what makes it true for a person, and what ends it.
CLOSURES = {
    "placeholder": (
        "insert into argus_private.account_placeholders (id) values (%(person)s)",
        "delete from argus_private.account_placeholders where id = %(person)s",
    ),
    "deletion_in_flight": (
        "insert into argus_private.account_deletion_runs"
        " (subject_hash, user_id, analytics_distinct_id, status)"
        " values (%(digest)s, %(person)s, %(digest)s, 'started')",
        "delete from argus_private.account_deletion_runs where user_id = %(person)s",
    ),
    "soft_deleted": (
        "update auth.users set deleted_at = now() where id = %(person)s",
        "update auth.users set deleted_at = null where id = %(person)s",
    ),
    "banned": (
        "update auth.users set banned_until = now() + interval '1 day' where id = %(person)s",
        "update auth.users set banned_until = now() - interval '1 second' where id = %(person)s",
    ),
    "anonymous": (
        "update auth.users set is_anonymous = true where id = %(person)s",
        "update auth.users set is_anonymous = false where id = %(person)s",
    ),
    "disabled": (
        "insert into public.private_alpha_allowlist (email, role, disabled_at)"
        " select lower(btrim(email)), 'user', now() from auth.users where id = %(person)s"
        " on conflict (email) do update set disabled_at = excluded.disabled_at",
        "update public.private_alpha_allowlist set disabled_at = null"
        " where email = (select lower(btrim(email)) from auth.users where id = %(person)s)",
    ),
}


def _run(statement: str, person: str) -> None:
    digest = hashlib.sha256(person.encode()).hexdigest()
    with psycopg.connect(DSN) as db:
        db.execute(statement, {"person": person, "digest": digest})


def close_account(person: str, fact: str) -> None:
    _run(CLOSURES[fact][0], person)


def open_account(person: str, fact: str) -> None:
    _run(CLOSURES[fact][1], person)


@contextmanager
def closed_account(person: str, fact: str) -> Iterator[None]:
    close_account(person, fact)
    try:
        yield
    finally:
        open_account(person, fact)
