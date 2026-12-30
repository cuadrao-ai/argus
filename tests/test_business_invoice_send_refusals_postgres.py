"""What a send never does: go out twice or unsaved, take back an acceptance,
believe an answer about another document, or serve a person who may not send."""

from __future__ import annotations

from uuid import UUID

import psycopg
import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.store import InvoiceError

from tests import invoice_issuance_support as support
from tests import test_business_invoice_issuance_postgres as sending
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FIRST, FakeFiscalService
from tests.tax_id_support import business_rnc
from tests.test_business_spaces_migration_postgres import owned_space

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
    pytest.mark.parametrize("desk", ["rnc"], indirect=True),
]
ACCEPTED, REJECTED, TEMPORARY = sending.ACCEPTED, sending.REJECTED, sending.TEMPORARY
send, notice = sending.send, sending.notice
MONEY = ("financial_import_events", "financial_records", "financial_accounts")


def attempts(desk, saved) -> int:
    return desk.one(
        "select count(*) from public.business_invoice_issues where invoice_id=%s",
        (saved.id,),
    )


async def test_a_refusal_that_can_have_left_a_document_is_never_sent_again(desk):
    unsure = FiscalProviderError(TEMPORARY.code)
    provider = FakeFiscalService(unsure, ACCEPTED)
    _, row = await send(desk, provider)
    assert len(provider.sent) == 1
    assert (row["state"], row["sequence_consumed"]) == ("unknown", None)


async def test_a_later_rejection_never_takes_an_acceptance_back(desk):
    def money() -> list[int]:
        count = "select count(*) from public.{} where owner_space_id=%s"
        return [desk.one(count.format(table), (desk.owner.space_id,)) for table in MONEY]

    before = money()
    provider = FakeFiscalService(ACCEPTED)
    saved, row = await send(desk, provider)
    assert (row["state"], row["artifacts_ready"]) == ("accepted", False)
    provider.settle(**REJECTED)
    service = desk.service(provider)
    assert await service.callback(notice(provider.documents[row["provider_document_id"]]))
    await service.reconcile(desk.owner, None, saved.id)
    assert len(provider.reads) == 2 and len(provider.sent) == 1
    assert desk.latest(saved) == row
    assert desk.store.invoice(desk.owner, None, saved.id).stage == "issued"
    assert money() == before


async def sent_with_a_second_document(desk):
    """A send that waits for its answer, and an accepted document that is not its
    own but has its number."""
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    ours = provider.documents[row["provider_document_id"]]
    other = provider.document(desk.company, desk.issuer, "E32", row["number"], **ACCEPTED)
    return provider, saved, row, ours, other


@pytest.mark.parametrize("about", ["another document", "another issuer"])
async def test_a_callback_about_another_document_or_issuer_reads_nothing(desk, about):
    provider, saved, row, ours, other = await sent_with_a_second_document(desk)
    named = {
        "another document": notice(other),
        "another issuer": notice(ours, companyIdentification=business_rnc()),
    }[about]
    assert await desk.service(provider).callback(named)
    assert provider.reads == [] and desk.latest(saved) == row


async def test_a_read_that_answers_with_another_document_is_refused(desk):
    provider, saved, row, ours, other = await sent_with_a_second_document(desk)
    provider.documents[ours.document_id] = other
    with pytest.raises(InvoiceError, match="invoice_observation_conflict"):
        await desk.service(provider).reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved) == row


async def test_nothing_goes_out_when_the_send_was_not_saved(desk):
    saved = desk.save()
    body = desk.reviewed(saved)
    provider = FakeFiscalService(ACCEPTED)
    with desk.pool.connection() as db:
        db.execute(
            "create function public.invoice_test_commit_failure() returns trigger"
            " language plpgsql as $$ begin raise exception 'synthetic_commit_failure'; end $$"
        )
        db.execute(
            "create constraint trigger invoice_test_commit_failure after insert"
            " on public.business_invoice_issues deferrable initially deferred for each row"
            f" when (new.invoice_id='{saved.id}'::uuid)"
            " execute function public.invoice_test_commit_failure()"
        )
    try:
        with pytest.raises(psycopg.Error, match="synthetic_commit_failure"):
            await desk.service(provider).issue(desk.owner, None, saved.id, body)
        assert provider.sent == [] and attempts(desk, saved) == 0
    finally:
        with desk.pool.connection() as db:
            db.execute(
                "drop trigger invoice_test_commit_failure"
                " on public.business_invoice_issues"
            )
            db.execute("drop function public.invoice_test_commit_failure()")
    _, row = await send(desk, provider, saved)
    assert (row["state"], row["number"]) == ("accepted", FIRST["E32"])


@pytest.mark.parametrize(
    "who", ["removed", "of a closed Business", "of another Business"]
)
async def test_a_person_who_may_not_send_reaches_no_service(desk, users, who):
    saved = desk.save()
    body = desk.reviewed(saved)
    person, code = desk.role("editor"), "business_record_not_found"
    with desk.pool.connection() as db:
        if who == "removed":
            db.execute(
                "update public.business_client_grants set revoked_at=clock_timestamp()"
                " where space_id=%s and grantee_id=%s",
                (desk.owner.space_id, person.actor_id),
            )
        elif who == "of a closed Business":
            person, code = desk.owner, "business_closed"
            db.execute(
                "update public.spaces set closed_at=clock_timestamp() where id=%s",
                (desk.owner.space_id,),
            )
        else:
            own = UUID(owned_space(db, users["other"]))
            person = TrustedActor(
                actor_id=person.actor_id, space_id=own, actor_kind="member"
            )
    provider = FakeFiscalService(ACCEPTED)
    service = desk.service(provider)
    with pytest.raises(ActionError, match=code):
        await service.issue(person, None, saved.id, body)
    with pytest.raises(ActionError, match=code):
        await service.reconcile(person, None, saved.id)
    assert provider.sent == [] and provider.reads == [] and attempts(desk, saved) == 0
