"""A first certificate upload finds the company that the service already has, and
makes one only after a complete read of the list."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from uuid import UUID

import pytest
from argus.domain.business.invoicing import certificate
from argus.domain.business.invoicing.provider_client import (
    CertificateResult,
    FiscalProviderError,
)
from argus.domain.business.invoicing.store import InvoiceError
from pydantic import SecretStr

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FakeCertificateService
from tests.test_business_spaces_migration_postgres import owned_space

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]

KNOWN = CertificateResult("company-known", date(2030, 1, 2))
MADE = CertificateResult("company-made", date(2031, 1, 2))
UNSURE = FiscalProviderError("transport_uncertain")


async def upload(desk, service, person=None):
    return await certificate.forward_certificate(
        desk.pool,
        person or desk.owner,
        None,
        service,
        b"synthetic file",
        SecretStr("synthetic-pass"),
    )


def companies_sent(service) -> list[str | None]:
    return [company_id for company_id, *_ in service.received]


def held(desk) -> bool:
    return desk.one(
        "select certificate_claim is not null from public.business_invoice_setup"
        " where space_id=%s",
        (desk.owner.space_id,),
    )


def company(desk) -> str | None:
    return desk.one(
        "select company_id from public.business_invoice_setup where space_id=%s",
        (desk.owner.space_id,),
    )


@pytest.mark.parametrize("after_an_unsure_upload", [True, False])
async def test_a_company_the_service_already_has_gets_the_certificate(
    desk, after_an_unsure_upload
):
    desk.without_certificate()
    if after_an_unsure_upload:
        desk.hold_certificate(-1)
    service = FakeCertificateService(KNOWN, known=KNOWN.company_id)
    saved = await upload(desk, service)
    assert saved.expires_on == KNOWN.expires_on
    assert service.lookups == [desk.issuer]
    assert companies_sent(service) == [KNOWN.company_id]
    assert (company(desk), held(desk)) == (KNOWN.company_id, False)


async def test_a_complete_list_without_the_company_lets_it_be_made(desk):
    desk.without_certificate()
    desk.hold_certificate(-1)
    service = FakeCertificateService(MADE)
    await upload(desk, service)
    assert service.lookups == [desk.issuer]
    assert companies_sent(service) == [None]
    assert (company(desk), held(desk)) == (MADE.company_id, False)


@pytest.mark.parametrize("code", ["service_unreachable", "lookup_incomplete"])
async def test_a_failed_read_sends_nothing_and_the_next_try_reads_again(desk, code):
    desk.without_certificate()
    desk.hold_certificate(-1)
    failing = FakeCertificateService(MADE, known=FiscalProviderError(code))
    with pytest.raises(InvoiceError, match="invoice_certificate_pending") as refusal:
        await upload(desk, failing)
    assert refusal.value.result.outcome == "stale_version"
    assert (failing.received, held(desk)) == ([], True)
    service = FakeCertificateService(KNOWN, known=KNOWN.company_id)
    await upload(desk, service)
    assert companies_sent(service) == [KNOWN.company_id]


async def test_a_read_that_takes_too_long_counts_as_failed(desk, monkeypatch):
    desk.without_certificate()
    monkeypatch.setattr(certificate, "LOOKUP_TIME", timedelta(seconds=0.01))

    class Slow(FakeCertificateService):
        async def associated_company(self, issuer):
            await asyncio.sleep(5)

    service = Slow(MADE)
    with pytest.raises(InvoiceError, match="invoice_certificate_pending"):
        await upload(desk, service)
    assert service.received == []


@pytest.mark.parametrize("after_an_unsure_upload", [True, False])
async def test_two_people_at_once_make_one_company(desk, after_an_unsure_upload):
    desk.without_certificate()
    if after_an_unsure_upload:
        desk.hold_certificate(-1)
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
    assert company(desk) == MADE.company_id


async def test_an_upload_that_gave_way_cannot_save_its_late_answer(desk):
    desk.without_certificate()
    slow = FakeCertificateService(MADE)

    async def meanwhile():
        desk.hold_certificate(-1)
        await upload(desk, FakeCertificateService(KNOWN, known=KNOWN.company_id))

    slow.before_answer = meanwhile
    with pytest.raises(InvoiceError, match="invoice_certificate_pending"):
        await upload(desk, slow)
    assert company(desk) == KNOWN.company_id


async def test_a_refused_file_for_a_known_company_can_be_corrected_at_once(desk):
    desk.without_certificate()
    wrong = FakeCertificateService(
        FiscalProviderError("certificate_password"), known=KNOWN.company_id
    )
    with pytest.raises(InvoiceError, match="certificate_password"):
        await upload(desk, wrong)
    assert (company(desk), held(desk)) == (None, False)
    await upload(desk, FakeCertificateService(KNOWN, known=KNOWN.company_id))
    assert company(desk) == KNOWN.company_id


async def test_an_unsure_first_upload_waits_and_then_finds_its_company(desk):
    desk.without_certificate()
    with pytest.raises(InvoiceError, match="transport_uncertain"):
        await upload(desk, FakeCertificateService(UNSURE))
    service = FakeCertificateService(KNOWN, known=KNOWN.company_id)
    with pytest.raises(InvoiceError, match="invoice_certificate_pending"):
        await upload(desk, service)
    assert service.lookups == []
    desk.hold_certificate(-1)
    await upload(desk, service)
    assert companies_sent(service) == [KNOWN.company_id]


async def test_a_business_takes_over_the_company_of_a_closed_one(desk, users):
    """The tax ID has one open Business, so the old one can no longer send."""
    desk.without_certificate()
    with desk.pool.connection() as db:
        closed = UUID(owned_space(db, users["other"]))
        db.execute(
            "insert into public.business_invoice_setup"
            "(space_id,company_id,certificate_rnc,certificate_expires_on)"
            " values(%s,%s,%s,%s)",
            (closed, KNOWN.company_id, desk.issuer, KNOWN.expires_on),
        )
    await upload(desk, FakeCertificateService(KNOWN, known=KNOWN.company_id))
    assert company(desk) == KNOWN.company_id
