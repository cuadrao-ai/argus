"""People leave, sent invoices stay. Deleting an account never changes what was
sent, never leaves the person's id behind, and never blocks the outcome."""

from __future__ import annotations

import json
from uuid import UUID

import psycopg
import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.invoice_issuance import InvoiceIssue
from argus.domain.business.custody_graph import (
    PostgresBusinessCustodyGraph,
    rows_holding,
)

from tests import test_business_account_deletion_postgres as deletion
from tests import test_business_custody_graph_postgres as graph
from tests import test_business_person_rows_postgres as people
from tests import test_business_purge_postgres as purge
from tests.invoice_issuance_support import FakeFiscalService, set_up_desk

users = graph.users
actions = graph.actions
prepared = graph.prepared
custody = graph.custody
pytestmark = [graph.pytestmark, pytest.mark.owner_acts, pytest.mark.asyncio]
_TABLES = ("business_invoice_issues", "business_action_receipts")


@pytest.fixture
def desk(custody):
    w = custody
    with set_up_desk(w["pool"], UUID(w["space"]), w["old"], w["users"]["other"]) as desk:
        yield desk


def sent_row(desk, claim) -> dict:
    return desk.one(
        "select to_jsonb(i)-'actor' from public.business_invoice_issues i where id=%s",
        (claim["id"],),
    )


def names(desk, person: str) -> list[str]:
    return [
        table
        for table in _TABLES
        if desk.one(
            f"select 1 from public.{table} t where space_id=%s and strpos(to_jsonb(t)::text,%s)>0",
            (desk.owner.space_id, person),
        )
    ]


async def accept(desk, provider, claim) -> None:
    """The answer arrives, read by a callback that no person signed in for."""
    keys = ("company_id", "issuer", "kind", "number")
    document = provider.document(*(claim[key] for key in keys))
    provider.sign(document.document_id, claim["payload"])
    notice = {"id": document.document_id, "documentNumber": claim["number"]}
    assert await desk.service(provider).callback(json.dumps(notice).encode())


async def test_a_member_leaves_and_the_outcome_still_arrives(custody, desk):
    member = desk.role("editor")
    claim = desk.claim(desk.save(), member)
    before, person = sent_row(desk, claim), str(member.actor_id)
    assert names(desk, person) == ["business_invoice_issues"]
    with (
        pytest.raises(psycopg.errors.CheckViolation, match="detachment_required"),
        desk.pool.connection() as db,
        db.transaction(),
    ):
        db.execute("delete from auth.users where id=%s", (person,))
    assert deletion.command(custody).delete_account(user_id=person).status == "done"
    assert sent_row(desk, claim) == before
    assert names(desk, person) == []
    await accept(desk, FakeFiscalService(), claim)
    assert sent_row(desk, claim)["state"] == "accepted"
    assert names(desk, person) == []
    alias = desk.one(
        "select actor_id::text from argus_private.business_departure_aliases where space_id=%s",
        (desk.owner.space_id,),
    )
    assert names(desk, alias) == list(_TABLES)


async def test_the_creator_leaves_and_the_invoice_goes_with_its_business(
    custody, desk, monkeypatch
):
    w = custody
    saved = desk.save()
    claim = desk.claim(saved)
    before = sent_row(desk, claim)
    deletion.close(w)
    assert deletion.command(w).delete_account(user_id=w["old"]).status == "done"
    assert sent_row(desk, claim) == before
    assert names(desk, w["old"]) == []
    with pytest.raises(ActionError):
        desk.issues.latest(desk.owner, None, saved.id)
    await accept(desk, FakeFiscalService(), claim)
    assert sent_row(desk, claim)["state"] == "accepted"
    assert desk.one(
        "select 1 from public.business_invoice_archive where issue_id=%s", (claim["id"],)
    )

    reserved = desk.one(
        "select last_reserved from argus_private.business_invoice_series"
        " where issuer_key=sha256(%s) and kind='E32'",
        (desk.issuer.encode(),),
    )
    purge.remover(w, monkeypatch)
    purge.expiry(w)
    assert deletion.command(w).resume_pending(idle_seconds=0)["done"] == 1
    for table in ("issues", "issue_observations", "archive", "setup"):
        assert not desk.one(
            f"select 1 from public.business_invoice_{table} where space_id=%s",
            (desk.owner.space_id,),
        )
    assert not desk.one(
        "select 1 from argus_private.business_invoice_ranges where space_id=%s",
        (desk.owner.space_id,),
    )
    # The number stays used after everything else is gone.
    assert reserved == desk.one(
        "select last_reserved from argus_private.business_invoice_series"
        " where issuer_key=sha256(%s) and kind='E32'",
        (desk.issuer.encode(),),
    )
    with desk.pool.connection() as db:
        db.execute(
            "delete from argus_private.business_purge_runs where space_id=%s",
            (w["space"],),
        )


async def test_a_new_owner_never_reopens_a_send(custody, desk):
    saved = desk.save()
    claim = desk.claim(saved)
    again = InvoiceIssue(expected_version=saved.version, digest=claim["review_digest"])
    deletion.transfer(custody)
    provider = FakeFiscalService()
    await desk.service(provider).issue(desk.other, None, saved.id, again)
    with pytest.raises(ActionError, match="invoice_already_prepared"):
        desk.issues.review(desk.other, None, saved.id, saved.version)
    assert provider.sent == []


async def test_people_and_businesses_leave_without_the_tables_of_the_first_trial(
    custody, desk
):
    """A later release drops its two tables, after the code that read them."""
    w = custody
    member = desk.role("editor")
    claim = desk.claim(desk.save(), member)
    person, sent = str(member.actor_id), "business_invoice_issues"
    with psycopg.connect(graph.shared.DSN) as db, db.transaction(force_rollback=True):
        db.execute(
            "drop table public.business_fiscal_observations,"
            " public.business_fiscal_operations cascade"
        )
        # The move of a Business and its removal walk the same rows.
        scope = PostgresBusinessCustodyGraph._scope(db, w["space"], w["old"])
        walked = PostgresBusinessCustodyGraph._lock_graph(db, scope, w["old"])
        assert [row["id"] for _, row in walked[sent]] == [str(claim["id"])]
        assert sent in {table for table, *_ in rows_holding(db, w["space"], person)}
        with people._departed(db, person):
            assert not list(rows_holding(db, w["space"], person))


@pytest.mark.parametrize(
    "change",
    [
        "actor=jsonb_set(actor,'{actor_id}',to_jsonb(gen_random_uuid()::text))",
        "actor='{}'",
    ],
)
async def test_only_a_departure_or_a_custody_move_rewrites_who_sent_it(desk, change):
    claim = desk.claim(desk.save())
    with (
        pytest.raises(psycopg.errors.CheckViolation, match="invoice_issue_immutable"),
        desk.pool.connection() as db,
        db.transaction(),
    ):
        db.execute(
            f"update public.business_invoice_issues set {change} where id=%s",
            (claim["id"],),
        )
