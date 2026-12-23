"""Temporary: times the account and sender link reads before and after. Removed before review."""

from __future__ import annotations

from statistics import median
from time import perf_counter

import psycopg
import pytest
from argus.api.request_identity import _FACTS_SQL
from argus.domain.account_facts import account_open_sql
from argus.domain.business.authority import _GRANT_ORDER, _LIVE_AUTHORITY
from argus.domain.business.memberships import admits_email_sql
from argus.domain.ingestion.whatsapp.senders import WORKING_LINK

from tests.test_business_spaces_migration_postgres import connection, owned_space
from tests.test_financial_accounts_postgres import DSN

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable local database is not configured")

BEFORE_FACTS = """
select
    u.email,
    u.raw_user_meta_data,
    u.is_anonymous,
    u.deleted_at is not null,
    coalesce(u.banned_until > clock_timestamp(), false),
    exists (
        select 1
        from auth.sessions as s
        where s.id = %s
          and s.user_id = u.id
          and (s.not_after is null or s.not_after > clock_timestamp())
    ),
    exists (
        select 1 from argus_private.account_placeholders as p where p.id = u.id
    ),
    exists (
        select 1 from argus_private.account_deletion_runs as r where r.user_id = u.id
    ),
    a.role,
    a.disabled_at is not null,
    {business_admits},
    case when profile.id is null then null else to_jsonb(profile) end
from auth.users as u
left join public.private_alpha_allowlist as a on a.email = {email}
left join public.profiles as profile on profile.id = u.id
where u.id = %s
"""
BEFORE_LIVE = """select g.id, g.issuer_id, g.capabilities, g.business_role,
                g.expires_at is not null as expires,
                s.created_by::text as owner_id, s.current_owner_id::text, s.name, s.country, g.space_id,
                s.business_tax_id_type, s.business_rnc
            from public.business_client_grants g
            join public.spaces s on s.id=g.space_id
            join auth.users u on u.id=g.grantee_id
            where g.grantee_id=%s and g.revoked_at is null
                and (g.expires_at is null or g.expires_at > clock_timestamp())
                and 'read'=any(g.capabilities)
                and s.kind='business' and s.closed_at is null
                and coalesce(u.is_anonymous,false)=false"""
BEFORE_RECHECK = """with waiting as (select h.user_id,string_agg(row(h.id,h.xmin,c.version)::text,',' order by h.id) as files from public.whatsapp_held_files h join public.financial_source_connections c on c.id=h.connection_id where h.state='held' group by h.user_id) select w.user_id::text,md5(w.files || coalesce((select string_agg( row(l.id,l.xmin)::text,',' order by l.id) from public.whatsapp_sender_links l where l.destination_owner_id=w.user_id),'') || coalesce((select string_agg( row(g.id,g.xmin,s.xmin,g.expires_at <= now(), array(select row(a.id,a.xmin,a.expires_at <= now())::text from public.business_client_grants a where a.space_id=s.id order by a.id), array(select row(c.id,c.xmin)::text from public.business_receipt_reading_consents c where c.space_id=s.id order by c.id))::text,',' order by g.id) from public.business_client_grants g join public.spaces s on s.id=g.space_id where g.grantee_id=w.user_id),'')) from waiting w"""
AFTER_RECHECK = """with waiting as (select h.user_id,string_agg(row(h.id,h.xmin,c.version)::text,',' order by h.id) as files from public.whatsapp_held_files h join public.financial_source_connections c on c.id=h.connection_id where h.state='held' group by h.user_id) select w.user_id::text,md5(w.files || coalesce((select string_agg( row(l.id,l.xmin)::text,',' order by l.id) from public.whatsapp_sender_links l where l.destination_owner_id=w.user_id),'') || coalesce((select string_agg( row(g.id,g.xmin,s.xmin,g.expires_at <= now(), array(select row(a.id,a.xmin,a.expires_at <= now())::text from public.business_client_grants a where a.space_id=s.id order by a.id), array(select row(c.id,c.xmin)::text from public.business_receipt_reading_consents c where c.space_id=s.id order by c.id))::text,',' order by g.id) from public.business_client_grants g join public.spaces s on s.id=g.space_id where g.grantee_id=w.user_id),'') || (exists (select 1 from auth.users as u left join public.private_alpha_allowlist as a on a.email = lower(btrim(u.email)) where u.id = w.user_id and not (exists (select 1 from argus_private.account_placeholders as p where p.id = u.id) or exists (select 1 from argus_private.account_deletion_runs as r where r.user_id = u.id) or u.deleted_at is not null or coalesce(u.banned_until > clock_timestamp(), false) or coalesce(u.is_anonymous,false) or a.disabled_at is not null)))::text) from waiting w"""

ONE = " and g.space_id=%s and (%s::uuid is null or g.id=%s) " + _GRANT_ORDER + " limit 1 for share of g, s"
MANY = (
    " order by (s.current_owner_id=%s::uuid and s.business_legacy_default) desc,"
    " s.name, g.space_id, cardinality(g.capabilities) desc, g.created_at, g.id for share of g,s"
)
COLUMNS = (
    "select l.wa_id_hash,l.destination_owner_id::text,l.last4,l.linked_at,l.reply_language,"
    "l.id::text from public.whatsapp_sender_links l where "
)
RUNS = 1000


def _seed(db) -> tuple:  # noqa: ANN001
    db.execute(
        "insert into auth.users (id, email, is_anonymous)"
        " select gen_random_uuid(), 'timing-' || n || '@example.test', false"
        " from generate_series(1, 4000) n"
    )
    db.execute(
        "insert into public.private_alpha_allowlist (email, role)"
        " select 'timing-' || n || '@example.test', 'user' from generate_series(1, 2000) n"
    )
    db.execute(
        "insert into argus_private.account_placeholders (id)"
        " select gen_random_uuid() from generate_series(1, 200)"
    )
    db.execute(
        "insert into argus_private.account_deletion_runs (status, completed_at)"
        " select 'done', now() from generate_series(1, 200)"
    )
    people = [
        str(row[0])
        for row in db.execute(
            "select id from auth.users where email like 'timing-%' order by email limit 300"
        )
    ]
    person, spaces = people[0], []
    for index, someone in enumerate(people):
        for _ in range(5 if index == 0 else 1):
            made = owned_space(db, someone)
            if index == 0:
                spaces.append(made)
        db.execute(
            "insert into public.whatsapp_sender_links"
            " (destination_owner_id, wa_id_hash, last4, reply_language, status, linked_at)"
            " values (%s, sha256(%s::text::bytea), '0123', 'es-419', 'active', now())",
            (someone, someone),
        )
    session = db.execute(
        "insert into auth.sessions (id, user_id) values (gen_random_uuid(), %s) returning id",
        (person,),
    ).fetchone()[0]
    for table in (
        "auth.users", "auth.sessions", "public.private_alpha_allowlist",
        "argus_private.account_placeholders", "argus_private.account_deletion_runs",
        "public.spaces", "public.business_client_grants", "public.whatsapp_sender_links",
    ):
        db.execute(f"analyze {table}")
    sender = db.execute("select sha256(%s::text::bytea)", (person,)).fetchone()[0]
    return person, session, spaces[0], sender, people


def _wait(db, people: list[str]) -> None:  # noqa: ANN001
    """Two waiting files for each of ``people``."""
    for someone in people:
        for _ in range(2):
            db.execute(
                "insert into public.whatsapp_held_files"
                " (user_id, sender_link_id, provider_message_key, connection_id, reason, state, held_at)"
                " select %s::uuid, l.id, sha256(gen_random_uuid()::text::bytea), %s::uuid, 'no_match', 'held', now()"
                " from public.whatsapp_sender_links l where l.destination_owner_id = %s",
                (someone, connection(db, someone), someone),
            )
    db.execute("analyze public.whatsapp_held_files")
    db.execute("analyze public.financial_source_connections")


def _compare(db, name: str, sides: tuple, runs: int, *, prepare: bool, plan: bool) -> list[str]:  # noqa: ANN001
    spent: tuple[list[float], list[float]] = ([], [])
    for turn in range(runs + 50):
        for side in (0, 1) if turn % 2 else (1, 0):
            started = perf_counter()
            db.execute(*sides[side]).fetchall()
            if turn >= 50:
                spent[side].append((perf_counter() - started) * 1000)
    before, after = (median(times) for times in spent)
    lines = [f"READS prepared={prepare} {name}: before={before:.3f} ms after={after:.3f} ms"]
    if plan:
        for label, (statement, params) in zip(("before", "after"), sides, strict=True):
            shown = db.execute("explain (analyze, buffers, costs off) " + statement, params)
            lines += [f"PLAN {label} | {row[0]}" for row in shown.fetchall()]
    return lines


@pytest.mark.parametrize("prepare", [False, True])
def test_account_and_link_reads_keep_their_time(capsys: pytest.CaptureFixture, prepare: bool) -> None:
    with psycopg.connect(DSN) as db:
        db.prepare_threshold = 0 if prepare else None
        person, session, space, sender, people = _seed(db)
        email = "lower(btrim(u.email))"
        web = (session, person)
        one = (person, space, None, None)
        cases = {
            "web account facts": tuple(
                (BEFORE_FACTS.format(email=email, business_admits="false"), web)
                if side == "before" else (_FACTS_SQL[False], web)
                for side in ("before", "after")
            ),
            "web account facts, invitations on": (
                (BEFORE_FACTS.format(email=email, business_admits=admits_email_sql(email)), web),
                (_FACTS_SQL[True], web),
            ),
            "authorize": ((BEFORE_LIVE + ONE, one), (_LIVE_AUTHORITY + ONE, one)),
            "member_authorizations, 5 Businesses": (
                (BEFORE_LIVE + MANY, (person, person)),
                (
                    _LIVE_AUTHORITY + f" and {account_open_sql('%s')}" + MANY,
                    (person, person, person),
                ),
            ),
            "links of a delivery": (
                (COLUMNS + "l.wa_id_hash=any(%s) and l.status='active'", ([sender],)),
                (COLUMNS + f"l.wa_id_hash=any(%s) and {WORKING_LINK}", ([sender],)),
            ),
            "one link, held": (
                (COLUMNS + "l.wa_id_hash=%s and l.status='active' for share", (sender,)),
                (COLUMNS + f"l.wa_id_hash=%s and {WORKING_LINK} for share", (sender,)),
            ),
        }
        lines = []
        for name, sides in cases.items():
            rows = [db.execute(*side).fetchall() for side in sides]
            assert rows[0] == rows[1] and rows[0], name
            lines += _compare(db, name, sides, RUNS, prepare=prepare, plan=not prepare)
        recheck = ((BEFORE_RECHECK, ()), (AFTER_RECHECK, ()))
        lines += _compare(db, "waiting files, nobody waits", recheck, RUNS, prepare=prepare, plan=False)
        _wait(db, people[:5])
        lines += _compare(db, "waiting files, 5 senders", recheck, RUNS, prepare=prepare, plan=not prepare)
        _wait(db, people[5:100])
        lines += _compare(db, "waiting files, 100 senders", recheck, 200, prepare=prepare, plan=False)
        db.rollback()
    with capsys.disabled():
        print("\n" + "\n".join(lines))
