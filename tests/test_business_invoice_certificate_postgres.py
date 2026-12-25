"""A first certificate upload makes a company only after a complete read of the
service's list, and takes one from it only to finish its own create."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.invoicing import certificate
from argus.domain.business.invoicing.certificate_file import certificate_expiry
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.ledger import today

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests import test_invoicing_certificate_file as files
from tests.invoice_issuance_support import (
    FIRST,
    PASSWORD,
    FakeCertificateService,
    FakeFiscalService,
    Untouched,
    certificate_file,
)
from tests.test_business_spaces_migration_postgres import owned_space

children = files.children
desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]

KNOWN, MADE = "company-known", "company-made"
LAST_DAY = today() + timedelta(days=90)
FILE = certificate_file(LAST_DAY)
UNSURE = FiscalProviderError("transport_uncertain")
WRONG_PASSWORD = FiscalProviderError("certificate_password", no_document=True)
LINK_BY_HAND = "invoice_company_link_required"


async def upload(desk, service, person=None, file=FILE):
    return await certificate.forward_certificate(
        desk.pool, person or desk.owner, None, service, file, PASSWORD
    )


async def refused(desk, service, code: str, **given) -> ActionError:
    with pytest.raises(ActionError) as refusal:
        await upload(desk, service, **given)
    assert refusal.value.code == code
    return refusal.value


def companies_sent(service) -> list[str | None]:
    return [company_id for company_id, *_ in service.received]


def setup(desk, column: str):
    return desk.one(
        f"select {column} from public.business_invoice_setup where space_id=%s",
        (desk.owner.space_id,),
    )


def running(desk) -> bool:
    return setup(desk, "certificate_claim is not null")


def left_behind(desk) -> list[str | None]:
    """All that an upload can leave in the setup once it is over."""
    facts = (
        "company_id,certificate_rnc,certificate_expires_on::text,certificate_create_rnc"
    )
    return setup(desk, f"array[{facts}]") or [None] * 4


@pytest.fixture
def lists_known():
    return FakeCertificateService(KNOWN, known=(KNOWN,))


def by_an_editor(desk):
    return desk.role("editor")


def without_a_legal_name(desk):
    with desk.pool.connection() as db:
        db.execute(
            "update public.spaces set business_legal_name=null,"
            " business_legal_name_confirmed_at=null where id=%s",
            (desk.owner.space_id,),
        )


def during_another_upload(desk):
    desk.hold_certificate(60)


@pytest.mark.parametrize(
    ("happens", "code"),
    [
        (by_an_editor, "business_permission_denied"),
        (without_a_legal_name, "invoice_issuer_incomplete"),
        (during_another_upload, "invoice_certificate_pending"),
    ],
)
async def test_no_file_is_opened_for_an_upload_that_may_not_start(
    desk, children, happens, code
):
    person = happens(desk)
    await refused(desk, Untouched(), code, person=person, file=b"synthetic file")
    assert children == []


@pytest.mark.parametrize("earlier", ["nothing", "an unfinished create", "a certificate"])
async def test_a_file_that_cannot_sign_changes_nothing_and_the_next_one_can_start(
    desk, children, earlier
):
    if earlier != "a certificate":
        desk.without_certificate()
    if earlier == "an unfinished create":
        desk.hold_certificate(-1, created_for=desk.issuer)
        service, company = FakeCertificateService(KNOWN, known=(KNOWN,)), KNOWN
    else:
        service, company = FakeCertificateService(MADE), setup(desk, "company_id")
    before = left_behind(desk)
    await refused(desk, service, "certificate_format", file=b"synthetic file")
    assert (len(children), service.lookups, service.received) == (1, [], [])
    assert left_behind(desk) == before
    await upload(desk, service)
    assert companies_sent(service) == [company]


async def test_a_person_with_a_file_open_elsewhere_can_try_again_at_once(
    desk, children, lists_known
):
    desk.without_certificate()
    desk.hold_certificate(-1, created_for=desk.issuer)
    elsewhere = asyncio.create_task(
        certificate_expiry(files.HOSTILE, PASSWORD, desk.owner.actor_id)
    )
    while not (children or elsewhere.done()):
        await asyncio.sleep(0.01)
    refusal = await refused(desk, lists_known, "invoice_certificate_pending")
    assert refusal.result.outcome == "stale_version"
    assert (len(children), lists_known.lookups) == (1, [])
    elsewhere.cancel()
    await asyncio.wait([elsewhere])
    await upload(desk, lists_known)
    assert companies_sent(lists_known) == [KNOWN]


async def test_our_unfinished_create_gets_its_company_and_the_new_certificate(
    desk, lists_known
):
    desk.without_certificate()
    desk.hold_certificate(-1, created_for=desk.issuer)
    saved = await upload(desk, lists_known)
    assert saved.expires_on == LAST_DAY
    assert lists_known.lookups == [desk.issuer]
    assert companies_sent(lists_known) == [KNOWN]
    assert setup(desk, "company_id") == KNOWN
    assert (running(desk), setup(desk, "certificate_create_rnc")) == (False, None)


async def test_a_company_we_did_not_make_is_never_touched_on_any_try(desk, lists_known):
    desk.without_certificate()
    for _ in range(3):
        refusal = await refused(desk, lists_known, LINK_BY_HAND)
        assert refusal.result.outcome == "invalid_input"
        assert (running(desk), setup(desk, "certificate_create_rnc")) == (False, None)
    assert len(lists_known.lookups) == 3
    assert (lists_known.received, setup(desk, "company_id")) == ([], None)


async def test_an_upload_cut_off_before_its_create_proves_nothing(desk, lists_known):
    desk.without_certificate()
    desk.hold_certificate(-1)
    await refused(desk, lists_known, LINK_BY_HAND)
    assert lists_known.received == []


@pytest.mark.parametrize("our_create", [False, True])
async def test_the_company_of_a_closed_business_is_never_taken(
    desk, users, lists_known, our_create
):
    desk.without_certificate()
    if our_create:
        desk.hold_certificate(-1, created_for=desk.issuer)
    with desk.pool.connection() as db:
        closed = UUID(owned_space(db, users["other"]))
        db.execute(
            "insert into public.business_invoice_setup"
            "(space_id,company_id,certificate_rnc,certificate_expires_on)"
            " values(%s,%s,%s,%s)",
            (closed, KNOWN, desk.issuer, LAST_DAY),
        )
        db.execute(
            "update public.spaces set closed_at=clock_timestamp() where id=%s", (closed,)
        )
    for _ in range(2):
        await refused(desk, lists_known, LINK_BY_HAND)
    assert (lists_known.received, setup(desk, "company_id")) == ([], None)


async def test_two_companies_of_one_tax_id_are_linked_by_hand(desk):
    desk.without_certificate()
    desk.hold_certificate(-1, created_for=desk.issuer)
    service = FakeCertificateService(KNOWN, known=("one", "two"))
    await refused(desk, service, LINK_BY_HAND)
    assert service.received == []


async def test_a_create_for_the_old_tax_id_proves_nothing_for_the_new_one(
    desk, lists_known
):
    desk.without_certificate()
    await refused(desk, FakeCertificateService(UNSURE), "transport_uncertain")
    old, new = desk.issuer, desk.change_tax_id()
    desk.hold_certificate(-1, created_for=old)
    for _ in range(2):
        await refused(desk, lists_known, LINK_BY_HAND)
    assert lists_known.lookups == [new, new]
    assert lists_known.received == []


async def test_the_create_is_noted_before_it_goes_out(desk):
    desk.without_certificate()
    desk.hold_certificate(-1)
    service, noted = FakeCertificateService(MADE), []

    async def meanwhile():
        noted.append((setup(desk, "certificate_create_rnc"), running(desk)))

    service.before_answer = meanwhile
    await upload(desk, service)
    assert noted == [(desk.issuer, True)]
    assert (service.lookups, companies_sent(service)) == ([desk.issuer], [None])
    assert setup(desk, "company_id") == MADE
    assert (running(desk), setup(desk, "certificate_create_rnc")) == (False, None)


async def test_an_unsure_create_waits_and_then_finds_its_company(desk, lists_known):
    desk.without_certificate()
    await refused(desk, FakeCertificateService(UNSURE), "transport_uncertain")
    await refused(desk, lists_known, "invoice_certificate_pending")
    assert lists_known.lookups == []
    desk.hold_certificate(-1, created_for=setup(desk, "certificate_create_rnc"))
    await upload(desk, lists_known)
    assert companies_sent(lists_known) == [KNOWN]


@pytest.mark.parametrize("earlier_unsure_create", [False, True])
async def test_a_refused_create_leaves_only_an_earlier_unfinished_one(
    desk, lists_known, earlier_unsure_create
):
    desk.without_certificate()
    if earlier_unsure_create:
        desk.hold_certificate(-1, created_for=desk.issuer)
    await refused(desk, FakeCertificateService(WRONG_PASSWORD), "certificate_password")
    assert not running(desk)
    if earlier_unsure_create:
        await upload(desk, lists_known)
    else:
        await refused(desk, lists_known, LINK_BY_HAND)
    assert len(lists_known.received) == earlier_unsure_create


async def test_a_wrong_file_for_our_own_company_can_be_corrected_at_once(
    desk, lists_known
):
    desk.without_certificate()
    desk.hold_certificate(-1, created_for=desk.issuer)
    wrong = FakeCertificateService(WRONG_PASSWORD, known=(KNOWN,))
    await refused(desk, wrong, "certificate_password")
    assert (setup(desk, "company_id"), running(desk)) == (None, False)
    await upload(desk, lists_known)
    assert setup(desk, "company_id") == KNOWN


@pytest.mark.parametrize("code", ["service_unreachable", "lookup_incomplete"])
async def test_a_failed_read_sends_nothing_and_the_next_try_reads_again(
    desk, lists_known, code
):
    desk.without_certificate()
    desk.hold_certificate(-1, created_for=desk.issuer)
    failing = FakeCertificateService(MADE, known=FiscalProviderError(code))
    refusal = await refused(desk, failing, "invoice_certificate_pending")
    assert refusal.result.outcome == "stale_version"
    assert failing.received == []
    await upload(desk, lists_known)
    assert companies_sent(lists_known) == [KNOWN]


async def test_a_read_that_takes_too_long_counts_as_failed(desk, monkeypatch):
    desk.without_certificate()
    monkeypatch.setattr(certificate, "LOOKUP_TIME", timedelta(seconds=0.01))

    class Slow(FakeCertificateService):
        async def associated_companies(self, issuer):
            await asyncio.sleep(5)

    service = Slow(MADE)
    await refused(desk, service, "invoice_certificate_pending")
    assert (service.received, setup(desk, "certificate_create_rnc")) == ([], None)


@pytest.mark.parametrize("earlier_unsure_create", [True, False])
async def test_two_people_at_once_make_one_company(desk, earlier_unsure_create):
    desk.without_certificate()
    if earlier_unsure_create:
        desk.hold_certificate(-1, created_for=desk.issuer)
    people, others_answered = (desk.owner, desk.role("admin")) * 3, asyncio.Event()
    service = FakeCertificateService(MADE)
    service.before_answer = others_answered.wait
    uploads = [asyncio.create_task(upload(desk, service, person)) for person in people]
    for _ in range(500):
        if sum(task.done() for task in uploads) == len(people) - 1:
            break
        await asyncio.sleep(0.01)
    others_answered.set()
    results = await asyncio.gather(*uploads, return_exceptions=True)
    codes = sorted(getattr(result, "code", "saved") for result in results)
    assert codes == ["invoice_certificate_pending"] * 5 + ["saved"]
    assert (service.lookups, companies_sent(service)) == ([desk.issuer], [None])
    assert setup(desk, "company_id") == MADE


async def test_an_upload_that_gave_way_cannot_save_its_late_answer(desk, lists_known):
    desk.without_certificate()
    slow = FakeCertificateService(MADE)

    async def meanwhile():
        desk.hold_certificate(-1, created_for=desk.issuer)
        await upload(desk, lists_known)

    slow.before_answer = meanwhile
    await refused(desk, slow, "invoice_certificate_pending")
    assert setup(desk, "company_id") == KNOWN


@pytest.mark.parametrize("during", ["the list read", "the create"])
async def test_a_tax_id_that_changes_during_the_upload_binds_nothing(desk, during):
    desk.without_certificate()
    service, old = FakeCertificateService(MADE), desk.issuer
    if during == "the create":

        async def meanwhile():
            desk.change_tax_id()

        service.before_answer = meanwhile
    else:

        async def changed(issuer):
            desk.change_tax_id()
            return ()

        service.associated_companies = changed
    await refused(desk, service, "invoice_certificate_rnc_changed")
    sent = during == "the create"
    assert len(service.received) == sent
    assert setup(desk, "certificate_create_rnc") == (old if sent else None)
    assert (setup(desk, "company_id"), running(desk)) == (None, False)


async def test_a_new_tax_id_needs_its_own_company_and_never_sends_with_the_old_one(desk):
    provider = FakeFiscalService()
    first = desk.save()
    await desk.service(provider).issue(desk.owner, None, first.id, desk.reviewed(first))
    before = desk.latest(first)
    assert (before["company_id"], before["issuer"]) == (desk.company, desk.issuer)

    new = desk.change_tax_id()
    second = desk.save()
    with pytest.raises(InvoiceError, match="invoice_certificate_required"):
        desk.reviewed(second)

    service = FakeCertificateService(MADE)
    await upload(desk, service)
    assert (service.lookups, companies_sent(service)) == ([new], [None])
    await desk.service(provider).issue(desk.owner, None, second.id, desk.reviewed(second))
    after = desk.latest(second)
    assert (after["company_id"], after["issuer"]) == (MADE, new)
    assert after["number"] == FIRST["E32"]

    provider.settle(processing="FINISHED", legal="ACCEPTED", sequence_consumed=True)
    await desk.service(provider).reconcile(desk.owner, None, first.id)
    kept = desk.latest(first)
    assert kept["state"] == "accepted"
    for fact in ("company_id", "issuer", "number", "provider_document_id"):
        assert kept[fact] == before[fact]


async def test_a_refused_upload_after_a_change_never_brings_the_old_company_back(
    desk, lists_known
):
    old = desk.issuer
    desk.change_tax_id()
    await refused(desk, lists_known, LINK_BY_HAND)
    assert (setup(desk, "company_id"), setup(desk, "certificate_rnc")) == (
        desk.company,
        old,
    )
    with pytest.raises(InvoiceError, match="invoice_certificate_required"):
        desk.reviewed(desk.save())
