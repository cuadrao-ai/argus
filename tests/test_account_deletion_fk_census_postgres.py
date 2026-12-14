"""Lane 6 FK census: what a plain auth.users delete blocks on and what it takes.

Real PostgreSQL with every migration applied (``ARGUS_DISPOSABLE_DATABASE_URL``).
Builds user A who shares plans, groups, records and households with B (and a
departed C), then deletes A from auth.users inside a transaction that is always
rolled back. Each blocking constraint or trigger is recorded and lifted only
inside that transaction, so the delete can continue and show every blocker and
every cascade. Nothing here changes the schema outside the rolled-back
transaction, and no deletion command exists yet: this is the evidence Lane 6
starts from. See docs/specs/lanes/account-deletion-fk-census.md.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.owner_scope import PERSONAL
from argus.domain.recording.asset_schemas import AssetDetailsRequest
from argus.domain.recording.assets import AssetService
from argus.domain.recording.service import FinancialAccountService
from psycopg_pool import ConnectionPool

from tests.account_deletion_census import PROTECTED_HISTORY, sweep, user_columns
from tests.account_deletion_fixtures import DSN, NOW, account, key
from tests.account_deletion_fixtures import lane as lane  # noqa: F401 - fixture
from tests.account_deletion_retained_rows import (
    add_retained_member,
    seed_allocation,
    seed_contribution,
    seed_departure,
    seed_grant,
    seed_invitation_history,
    seed_plan,
    seed_retained_group,
)
from tests.financial_accounts.test_assets import create as create_asset

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")


CENSUS_DOC = (
    Path(__file__).resolve().parents[1] / "docs/specs/lanes/account-deletion-fk-census.md"
)
REPORT = Path(__file__).resolve().parents[1] / "temp/account-deletion-fk-census-report.md"

# Columns Priya's #782 note says the first Lane 6 census must name.
REQUIRED_COLUMNS = {
    ("public.financial_plan_links", "activity_owner_id"),
    ("public.household_plan_archived_claims", "activity_owner_id"),
    ("public.household_plan_archived_activities", "activity_owner_id"),
    ("public.financial_goal_allocations", "account_owner_id"),
    ("public.financial_goal_allocation_revisions", "account_owner_id"),
    ("public.financial_activity_memberships", "record_owner_id"),
    ("public.financial_goal_allocation_revisions", "contributor_membership_id"),
}

# Restricting keys the #782 handoff names from reading the migrations. The live
# delete must hit each of them, or the handoff is wrong.
HANDOFF_BLOCKERS = {
    ("public.financial_plan_definition_revisions", ("owner_id",)),
    ("public.financial_plan_definition_revisions", ("actor_id",)),
    ("public.household_plan_receipts", ("actor_id",)),
    ("public.household_plan_participants", ("membership_id", "household_id")),
    ("public.financial_plan_responsibilities", ("membership_id",)),
    ("public.household_plan_receipts", ("membership_id",)),
    ("public.financial_plan_links", ("contributor_membership_id",)),
    ("public.financial_goal_allocation_revisions", ("contributor_membership_id",)),
}
# Restricting in the catalog, but the live delete removes the row through the
# deleted person's own account first, so it never fires on its own.
CATALOG_ONLY_RESTRICT = (
    "public.financial_goal_allocations",
    ("contributor_membership_id",),
)


# --------------------------------------------------------------------------- #
# Scenario: A shares everything with B, C contributed to A's plan and left.
# --------------------------------------------------------------------------- #


def _bill(account_id):
    return dict(
        kind="bill",
        title="Shared bill",
        amount="100",
        currency="DOP",
        account_id=account_id,
        schedule=dict(cadence="once", start_date=NOW.date().isoformat()),
    )


def _goal(source, destination):
    schedule = dict(cadence="once", start_date=NOW.date().isoformat())
    return dict(
        kind="goal",
        name="Shared savings",
        target="100",
        currency="DOP",
        destination_account_id=destination,
        contribution_plan=dict(source_account_id=source, amount="100", schedule=schedule),
    )


def build_world(services, pool):  # noqa: ANN001
    _, records, (a, b, c) = services
    aa, ad, ba, bd = [account(records, owner) for owner in (a, a, b, b)]
    loan = account(records, a, kind="other_debt")
    with pool.connection() as db, db.transaction():
        h1, amid = seed_retained_group(db, a, "First")
        bmid = add_retained_member(db, h1, b, "Bob")
        cmid = add_retained_member(db, h1, c, "Charlie")
        h2, b2 = seed_retained_group(db, b, "Second")
        a2 = add_retained_member(db, h2, a, "Alice")
        for group, sender, member, receiver in ((h1,a,bmid,b),(h1,a,cmid,c),(h2,b,a2,a)):
            seed_invitation_history(db, group, sender, member, receiver, NOW)

        for aid, owner, sender, receiver in ((aa,a,amid,bmid),(ba,b,bmid,amid),(ad,a,amid,bmid),(bd,b,bmid,amid)):
            seed_grant(db, h1, aid, owner, sender, receiver)
        schedule = dict(cadence="once", start_date=NOW.date().isoformat())
        owned = {}
        for kind, fields in {
            "budget": dict(name="Shared groceries", limit="100", currency="DOP", month=NOW.strftime("%Y-%m"), account_ids=[aa], category_ids=[], include_uncategorized=True),
            "bill": _bill(aa),
            "goal": _goal(aa, ad),
            "debt": dict(name="Shared debt", debt_account_id=loan, source_account_id=aa, amount="100", schedule=schedule),
        }.items():
            owned[kind] = seed_plan(db, records, h1, a, amid, kind, fields, [bmid], [(amid,7000),(bmid,3000)])
        seed_contribution(db, records, owned["bill"], a, amid, aa, "20")
        seed_contribution(db, records, owned["budget"], b, bmid, ba, "15")
        seed_contribution(db, records, owned["bill"], b, bmid, ba, "10")
        seed_contribution(db, records, owned["goal"], b, bmid, ba, "25", target=ad)
        seed_allocation(db, owned["goal"], b, bmid, bd)

        b_bill = seed_plan(db, records, h1, b, bmid, "bill", _bill(ba), [amid], [(bmid,5000),(amid,5000)])
        seed_contribution(db, records, b_bill, a, amid, aa, "30")
        b_goal = seed_plan(db, records, h1, b, bmid, "goal", _goal(ba, bd), [amid], [(bmid,5000),(amid,5000)])
        seed_contribution(db, records, b_goal, a, amid, aa, "40", target=bd)
        seed_allocation(db, b_goal, a, amid, ad)

    ca, bx = account(records, c), account(records, b)
    with pool.connection() as db, db.transaction():
        archived = seed_plan(db, records, h1, a, amid, "bill", _bill(aa), [bmid,cmid], [(amid,4000),(bmid,3000),(cmid,3000)])
        seed_contribution(db, records, archived, c, cmid, ca, "5")
        seed_departure(db, h1, cmid, NOW)
        h2_bill = seed_plan(db, records, h2, b, b2, "bill", _bill(ba), [a2], [(b2,6000),(a2,4000)])
        seed_contribution(db, records, h2_bill, a, a2, aa, "12")
        h2_goal = seed_plan(db, records, h2, b, b2, "goal", _goal(ba, bx), [a2], [(b2,6000),(a2,4000)])
        seed_allocation(db, h2_goal, a, a2, aa)
        seed_departure(db, h2, a2, NOW)

    # A's own private rows outside households.
    PostgresConnectionRepository(pool).create(
        user_id=a,
        source="plaid",
        external_ref="item-" + key(),
        label="Bank",
        now=NOW,
        secret=b"sealed",
        scope=PERSONAL,
    )
    with pool.connection() as conn:
        conn.execute(
            "insert into public.profiles(id,email) select id,email from auth.users where id=%s",
            (a,),
        )
        conversation = conn.execute(
            "insert into public.conversations(user_id,title) values (%s,'Census') returning id",
            (a,),
        ).fetchone()[0]
        conn.execute(
            "insert into public.messages(conversation_id,user_id,role,content) values (%s,%s,'user','hola')",
            (conversation, a),
        )
        conn.execute(
            "insert into public.feedback(user_id,type,message,context) values (%s,'account_deletion_request','Borrar',%s)",
            (a, json.dumps({"account_email": f"erasure-{a}@example.test"})),
        )

    # Same-owner keys that RESTRICT or NO ACTION inside A's own cascade: an
    # asset linked to one debt and then re-linked to another.
    accounts = FinancialAccountService(records, lambda: NOW)
    assets = AssetService(accounts)
    house = create_asset(accounts, a)
    debts = [create_asset(accounts, a, "other_debt", "1000000", 10000) for _ in range(2)]
    for debt in debts:
        version = records.get_account(
            user_id=a, account_id=house.account.id, scope=PERSONAL
        ).account.version
        assets.details(
            a,
            house.account.id,
            AssetDetailsRequest(
                expected_version=version,
                ownership_share_bps=5000,
                related_debt_account_id=debt.account.id,
            ),
            key(),
        )
    with pool.connection() as conn:
        b_side = {
            str(r[0])
            for r in conn.execute(
                "select id from public.household_members where user_id=%s", (b,)
            ).fetchall()
        }
        bindings = {
            str(r[0])
            for r in conn.execute(
                "select id from public.household_plan_bindings where household_id=any(%s::uuid[])",
                ([h1, h2],),
            ).fetchall()
        }
        a_side = {
            str(r[0])
            for r in conn.execute(
                "select id from public.household_members where user_id=%s", (a,)
            ).fetchall()
        }
    return dict(
        a=a,
        b=b,
        c=c,
        aa=aa,
        ba=ba,
        amid=amid,
        bmid=bmid,
        households=[h1, h2],
        own=a_side,
        b_markers={b, h1, h2} | b_side | bindings,
    )


# --------------------------------------------------------------------------- #
# Probe: delete A, lifting each blocker inside a rolled-back transaction.
# --------------------------------------------------------------------------- #


def _primary_keys(conn, table):  # noqa: ANN001
    return [
        r[0]
        for r in conn.execute(
            "select a.attname from pg_index i join pg_attribute a on a.attrelid=i.indrelid "
            "and a.attnum=any(i.indkey) where i.indrelid=%s::regclass and i.indisprimary "
            "order by array_position(i.indkey::int2[], a.attnum)",
            (table,),
        ).fetchall()
    ]


def _snapshot(conn, tables):  # noqa: ANN001
    result = {}
    for table, pk in tables.items():
        rows = {}
        for (row,) in conn.execute(f"select row_to_json(t)::jsonb from {table} t"):
            ident = (
                tuple(str(row[c]) for c in pk) if pk else json.dumps(row, sort_keys=True)
            )
            rows[ident] = row
        result[table] = rows
    return result


_FUNCTION = re.compile(r"function (?:\w+\.)?(\w+)\(")


def probe(conn, victim, keys):  # noqa: ANN001
    tables = {
        t: _primary_keys(conn, t)
        for t in {k.table for k in keys} | {k.referenced for k in keys}
        if not t.startswith("auth.")
    }
    by_name = {(k.table, k.name): k for k in keys}
    blockers, plain_error = [], None
    with conn.transaction(force_rollback=True):
        # Deferred keys would otherwise only fire at COMMIT, which never comes.
        conn.execute("set constraints all immediate")
        before = _snapshot(conn, tables)
        while True:
            try:
                with conn.transaction():
                    conn.execute("delete from auth.users where id=%s", (victim,))
                break
            except psycopg.errors.ForeignKeyViolation as error:
                diag = error.diag
                plain_error = plain_error or str(error).splitlines()[0]
                fk = by_name.get(
                    (f"{diag.schema_name}.{diag.table_name}", diag.constraint_name)
                )
                assert fk is not None, f"blocked by a key outside the sweep: {error}"
                blockers.append(("fk", fk))
                conn.execute(f'alter table {fk.table} drop constraint "{fk.name}"')
            except (
                psycopg.errors.CheckViolation,
                psycopg.errors.NotNullViolation,
            ) as error:
                # A SET NULL action can break a check or not-null rule on the
                # referencing row; a trigger can raise a check violation too.
                diag = error.diag
                plain_error = plain_error or str(error).splitlines()[0]
                if not diag.table_name or (
                    not diag.constraint_name and not diag.column_name
                ):
                    _lift_trigger(conn, error, blockers)
                    continue
                table = f"{diag.schema_name}.{diag.table_name}"
                cause = re.search(r'SET "(\w+)" = NULL', diag.context or "")
                if diag.constraint_name:
                    detail = pg_get_check(conn, table, diag.constraint_name)
                    blockers.append(
                        (
                            "check",
                            (
                                table,
                                diag.constraint_name,
                                detail,
                                cause and cause.group(1),
                            ),
                        )
                    )
                    conn.execute(
                        f'alter table {table} drop constraint "{diag.constraint_name}"'
                    )
                else:
                    blockers.append(
                        (
                            "not null",
                            (table, diag.column_name, "not null", diag.column_name),
                        )
                    )
                    conn.execute(
                        f'alter table {table} alter column "{diag.column_name}" drop not null'
                    )
            except psycopg.errors.RaiseException as error:
                plain_error = plain_error or str(error).splitlines()[0]
                _lift_trigger(conn, error, blockers)
        after = _snapshot(conn, tables)
    return plain_error, blockers, before, after


def pg_get_check(conn, table, name):  # noqa: ANN001
    return conn.execute(
        "select pg_get_constraintdef(oid) from pg_constraint where conrelid=%s::regclass and conname=%s",
        (table, name),
    ).fetchone()[0]


def _lift_trigger(conn, error, blockers):  # noqa: ANN001
    function = _FUNCTION.search(error.diag.context or "").group(1)
    triggers = conn.execute(
        "select t.tgrelid::regclass::text, t.tgname from pg_trigger t join pg_proc p "
        "on p.oid=t.tgfoid where p.proname=%s and not t.tgisinternal and t.tgenabled<>'D'",
        (function,),
    ).fetchall()
    assert triggers, error
    for table, name in triggers:
        blockers.append(("trigger", (table, name, function, str(error).splitlines()[0])))
        conn.execute(f'alter table {table} disable trigger "{name}"')


def _is_b_visible(row, markers):  # noqa: ANN001
    return any(str(v) in markers for v in row.values())


def outcomes(keys, before, after, markers, victim, own=frozenset()):  # noqa: ANN001
    removed = {
        t: {i: r for i, r in rows.items() if i not in after[t]}
        for t, rows in before.items()
    }
    changed = {
        t: {
            i: (r, after[t][i])
            for i, r in rows.items()
            if i in after[t] and after[t][i] != r
        }
        for t, rows in before.items()
    }
    removed["auth.users"] = {(victim,): {"id": victim}}
    per_key = {}
    for k in keys:
        gone = {
            tuple(str(r.get(c)) for c in k.referenced_columns)
            for r in removed.get(k.referenced, {}).values()
        }
        children = {
            i: r
            for i, r in before.get(k.table, {}).items()
            if tuple(str(r.get(c)) for c in k.columns) in gone
        }
        # Rows that point at one of A's rows even when that row was kept,
        # because a blocker held it or the probe never removed it.
        mine = {victim} | set(own)
        owned = {
            tuple(str(r.get(c)) for c in k.referenced_columns)
            for r in before.get(k.referenced, {}).values()
            if any(str(v) in mine for v in r.values())
        } | gone
        pinned = sum(
            1
            for r in before.get(k.table, {}).values()
            if tuple(str(r.get(c)) for c in k.columns) in owned
        )
        per_key[k] = dict(
            pinned=pinned,
            referencing=len(children),
            removed=sum(1 for i in children if i in removed[k.table]),
            nulled=sum(1 for i in children if i in changed[k.table]),
            survived=sum(
                1
                for i in children
                if i not in removed[k.table] and i not in changed[k.table]
            ),
            b_visible=sum(1 for r in children.values() if _is_b_visible(r, markers)),
        )
    per_table = {
        t: dict(
            removed=len(removed[t]),
            changed=len(changed[t]),
            b_visible_removed=sum(
                1 for r in removed[t].values() if _is_b_visible(r, markers)
            ),
            b_visible_changed=sum(
                1 for r, _ in changed[t].values() if _is_b_visible(r, markers)
            ),
            protected=t in PROTECTED_HISTORY,
        )
        for t in before
        if removed[t] or changed[t]
    }
    return per_key, per_table


def _report(plain_error, blockers, per_key, per_table) -> str:
    lines = [
        "# Account deletion FK census: live probe",
        "",
        f"Plain delete error: `{plain_error}`",
        "",
    ]
    lines += [
        "## Blockers, in the order Postgres raised them",
        "",
        "| # | Kind | Table | Columns or trigger | References | Action | Referencing rows | Survived after lift | B-visible |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for n, (kind, item) in enumerate(blockers, 1):
        if kind == "fk":
            o = per_key[item]
            lines.append(
                f"| {n} | FK | `{item.table}` | `{', '.join(item.columns)}` | `{item.referenced}` | {item.on_delete} | {o['referencing']} | {o['survived']} | {o['b_visible']} |"
            )
        elif kind == "trigger":
            table, name, function, message = item
            lines.append(
                f"| {n} | trigger | `{table}` | `{name}` ({function}) | | {message} | | | |"
            )
        else:
            table, name, detail, cause = item
            lines.append(
                f"| {n} | {kind} | `{table}` | `{name}` | SET NULL of `{cause}` | `{detail}` | | | |"
            )
    lines += [
        "",
        "## Every FK the fixture exercised",
        "",
        "| Table | Columns | References | Action | Referencing rows | Removed | Nulled | Survived | B-visible |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for k, o in per_key.items():
        if o["referencing"]:
            lines.append(
                f"| `{k.table}` | `{', '.join(k.columns)}` | `{k.referenced}` | {k.on_delete} | {o['referencing']} | {o['removed']} | {o['nulled']} | {o['survived']} | {o['b_visible']} |"
            )
    lines += [
        "",
        "## Rows the delete removed or changed, by table",
        "",
        "| Table | Removed | Changed | B-visible removed | B-visible changed | Protected history |",
        "|---|---|---|---|---|---|",
    ]
    for t, o in sorted(per_table.items()):
        lines.append(
            f"| `{t}` | {o['removed']} | {o['changed']} | {o['b_visible_removed']} | {o['b_visible_changed']} | {'yes' if o['protected'] else ''} |"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #


def _documented_rows():
    rows = set()
    for line in CENSUS_DOC.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].startswith("`") and cells[1].startswith("`"):
            table = cells[0].strip("`")
            referenced = cells[2].strip("`")
            rows.add(
                (
                    table if "." in table else "public." + table,
                    cells[1].strip("`").replace(" ", ""),
                    referenced if "." in referenced else "public." + referenced,
                    cells[3],
                    cells[4],
                    cells[5],
                )
            )
    return rows


def test_sweep_names_every_user_reference_and_the_census_document_matches_it():
    with psycopg.connect(DSN) as conn:
        keys = sweep(conn)
        columns = user_columns(conn, keys)
    assert keys, "the sweep found no foreign keys; are the migrations applied?"
    found = {(c.table, c.column): c for c in columns}
    missing = REQUIRED_COLUMNS - set(found)
    assert not missing, f"required user columns missing from the sweep: {missing}"
    for required in REQUIRED_COLUMNS:
        assert found[required].covered_by, f"{required} has no foreign key"
    in_db = {k.key for k in keys}
    documented = _documented_rows()
    stale = documented - in_db
    new = in_db - documented
    assert not stale and not new, (
        "docs/specs/lanes/account-deletion-fk-census.md is out of date with the "
        "schema. Run `python -m tests.account_deletion_census` against a migrated "
        "database and add or fix these rows, with a Lane 6 action for each.\n"
        f"Not in the schema any more: {sorted(stale)}\nNot in the census yet: {sorted(new)}"
    )
    unkeyed = {(c.table, c.column) for c in columns if not c.covered_by}
    documented_text = CENSUS_DOC.read_text(encoding="utf-8")
    for table, column in unkeyed:
        assert (
            f"`{table.removeprefix('public.')}.{column}`" in documented_text
        ), f"{table}.{column} holds a user id with no foreign key and is not in the census"


def test_deleting_a_sharing_user_reports_every_blocker_and_cascade(lane):  # noqa: F811
    with ConnectionPool(DSN, min_size=1, max_size=4, open=True) as pool:
        world = build_world(lane, pool)
    try:
        with psycopg.connect(DSN) as conn:
            keys = sweep(conn)
            plain_error, blockers, before, after = probe(conn, world["a"], keys)
            # The transaction was rolled back: A and the schema are intact.
            assert conn.execute(
                "select 1 from auth.users where id=%s", (world["a"],)
            ).fetchone()
            assert {k.name for k in sweep(conn)} == {k.name for k in keys}
        per_key, per_table = outcomes(
            keys, before, after, world["b_markers"], world["a"], world["own"]
        )
        digest_keys = {
            key.columns: result
            for key, result in per_key.items()
            if key.table == "argus_private.invite_code_digests"
        }
        household_digests = digest_keys[("household_invitation_id",)]
        assert household_digests["pinned"] == 3
        assert household_digests["referencing"] == 0
        assert household_digests["removed"] == 0
        beta_digests = digest_keys[("beta_invitation_id",)]
        assert beta_digests["pinned"] == beta_digests["referencing"] == 0
        report = _report(plain_error, blockers, per_key, per_table)
        REPORT.parent.mkdir(exist_ok=True)
        REPORT.write_text(report, encoding="utf-8")
        print(report)

        # Today a plain delete fails (decision 17's "What exists today").
        assert plain_error is not None and blockers
        blocking_keys = {
            (item.table, item.columns) for kind, item in blockers if kind == "fk"
        }
        assert all(item.blocks for kind, item in blockers if kind == "fk")
        assert HANDOFF_BLOCKERS <= blocking_keys, HANDOFF_BLOCKERS - blocking_keys
        assert CATALOG_ONLY_RESTRICT not in blocking_keys
        # The record-owner key is NO ACTION and initially deferred, so it fires
        # only because the probe runs `set constraints all immediate`. If that
        # line goes, the rolled-back delete never reaches the commit-time check.
        deferred = {
            item.name
            for kind, item in blockers
            if kind == "fk" and item.initially_deferred
        }
        assert (
            "financial_activity_original_record_revision" in deferred
        ), "no deferred key fired: the probe must run `set constraints all immediate`"
        kinds = {kind for kind, _ in blockers}
        # Beyond keys: the foreign-leg trigger and the active-household admin check.
        assert {"fk", "trigger", "check"} <= kinds
        triggers = {item[1] for kind, item in blockers if kind == "trigger"}
        assert "retain_foreign_activity" in triggers
        checks = {item[1] for kind, item in blockers if kind == "check"}
        assert "households_check" in checks
        # Every blocker leaves rows behind that Lane 6 must handle before the
        # auth delete, and some of them are rows B can see.
        assert all(
            per_key[item]["referencing"] for kind, item in blockers if kind == "fk"
        )
        assert any(per_key[item]["b_visible"] for kind, item in blockers if kind == "fk")
        # Cascades reach rows B can see: B's claims in plans A owned, the
        # allocations backing goals, and A's memberships in shared households.
        for table in (
            "public.financial_plan_links",
            "public.financial_goal_allocations",
            "public.household_members",
        ):
            assert per_table[table]["b_visible_removed"], table
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute(
                "delete from public.feedback where user_id=%s or context->>'account_email' like %s",
                (world["a"], f"%{world['a']}%"),
            )


def _seed_expired_guest_chat(conn) -> dict[str, str]:  # noqa: ANN001
    guest, conversation = str(uuid.uuid4()), str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=8)
    expires_at = created_at + timedelta(days=7)
    conn.execute(
        "insert into auth.users (id, email, is_anonymous) values (%s, null, true)",
        (guest,),
    )
    conn.execute("insert into public.profiles (id, email) values (%s, null)", (guest,))
    conn.execute(
        "insert into public.conversations (id, user_id, title)"
        " values (%s, %s, 'expired guest')",
        (conversation, guest),
    )
    conn.execute(
        "insert into public.messages (conversation_id, user_id, role, content)"
        " values (%s, %s, 'user', 'private content'),"
        "        (%s, %s, 'assistant', 'private reply')",
        (conversation, guest, conversation, guest),
    )
    conn.execute(
        "insert into public.guest_workspaces"
        " (user_id, conversation_id, created_at, expires_at) values (%s, %s, %s, %s)",
        (guest, conversation, created_at, expires_at),
    )
    conn.execute(
        "insert into public.feedback (user_id, type, message)"
        " values (%s, 'general', 'private cleanup proof')",
        (guest,),
    )
    conn.execute(
        "insert into public.usage_counters"
        " (user_id, resource, period, period_start, period_end, used_count, limit_count)"
        " values (%s, 'chat_messages', 'guest_session', %s, %s, 4, 10),"
        "        (%s, 'backtest_runs', 'guest_session', %s, %s, 1, 1)",
        (guest, created_at, expires_at, guest, created_at, expires_at),
    )
    conn.execute(
        "insert into public.checkpoints"
        " (thread_id, checkpoint_ns, checkpoint_id, checkpoint)"
        " values (%s, '', 'cleanup-checkpoint', '{}'::jsonb)",
        (conversation,),
    )
    conn.execute(
        "insert into public.checkpoint_blobs"
        " (thread_id, checkpoint_ns, channel, version, type, blob)"
        " values (%s, '', 'messages', '1', 'msgpack', null)",
        (conversation,),
    )
    conn.execute(
        "insert into public.checkpoint_writes"
        " (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, blob)"
        " values (%s, '', 'cleanup-checkpoint', 'cleanup-task', 0, 'messages',"
        "  'msgpack', %s)",
        (conversation, b"cleanup-checkpoint"),
    )
    return {"user_id": guest, "conversation_id": conversation}


def test_deleting_a_guest_with_a_chat_graph():
    """Guests use the same command, and nothing in their tree blocks it."""
    with psycopg.connect(DSN, autocommit=True) as conn:
        graph = _seed_expired_guest_chat(conn)
    guest = graph["user_id"]
    try:
        with psycopg.connect(DSN) as conn:
            keys = sweep(conn)
            plain_error, blockers, before, after = probe(conn, guest, keys)
        per_key, _ = outcomes(keys, before, after, set(), guest)
        assert plain_error is None and not blockers, blockers
        exercised = {
            (k.table, k.columns): o for k, o in per_key.items() if o["referencing"]
        }
        workspace = exercised[("public.guest_workspaces", ("user_id",))]
        assert workspace["removed"] == workspace["referencing"] == 1
        counters = exercised[("public.usage_counters", ("user_id",))]
        assert counters["removed"] == counters["referencing"] == 2
        # Nothing keyed to the guest by foreign key is left, but the agent
        # checkpoints, keyed by conversation id as text, are not reached.
        with psycopg.connect(DSN) as conn:
            assert (
                conn.execute(
                    "select count(*) from public.checkpoints where thread_id=%s",
                    (graph["conversation_id"],),
                ).fetchone()[0]
                == 1
            )
    finally:
        with psycopg.connect(DSN, autocommit=True) as conn:
            for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                conn.execute(
                    f"delete from public.{table} where thread_id=%s",
                    (graph["conversation_id"],),
                )
            conn.execute("delete from public.feedback where user_id=%s", (guest,))
            conn.execute("delete from auth.users where id=%s", (guest,))
