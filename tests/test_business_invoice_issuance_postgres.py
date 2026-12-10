from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
from argus.domain.business.contracts.invoice_issuance import InvoiceIssue
from argus.domain.business.contracts.invoicing import InvoiceWrite
from argus.domain.business.invoicing.issue_service import IssueService
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.numbering import RangeInput, add_range
from argus.domain.business.invoicing.provider_client import (
    FiscalProviderError,
    ProviderDocument,
)
from argus.domain.business.invoicing.store import InvoiceError, Store
from argus.domain.business.ledger import today
from psycopg.rows import dict_row

from tests import test_business_invoice_editor as invoice_fixtures
from tests import test_financial_accounts_postgres as shared
from tests.fiscal import conftest as fiscal

case_factory = fiscal.case_factory
lane = fiscal.lane
users = fiscal.users
draft = invoice_fixtures.draft
pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


class Fake:
    def __init__(self, *, fail: bool = False):
        self.calls = 0
        self.reads = 0
        self.document = None
        self.fail = fail

    async def create(self, company_id, issuer, kind, number, payload):
        self.calls += 1
        assert payload["idDoc"]["encf"] == number
        assert payload["totals"]["totalAmount"] == 35.4
        assert "mail" not in payload["sender"] and "mail" not in payload.get("buyer", {})
        self.document = ProviderDocument(
            issuer=issuer,
            number=number,
            kind=kind,
            document_id=uuid4().hex,
            company_id=company_id,
            processing="REGISTERED",
            legal="unreported",
        )
        await asyncio.sleep(0)
        if self.fail:
            raise FiscalProviderError("transport_uncertain")
        return self.document

    async def get(self, company_id, issuer, kind, number, document_id):
        self.reads += 1
        assert self.document.document_id == document_id
        return replace(
            self.document, processing="FINISHED", legal="ACCEPTED", sequence_consumed=True
        )


@pytest.fixture
def ready(lane, draft):
    store = Store(lane.store.pool)
    actor = lane.owner
    with (
        store.pool.connection() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as db,
    ):
        db.execute(
            "update public.spaces set business_rnc=%s,business_tax_id_type='rnc',"
            " business_legal_name=%s,business_legal_name_confirmed_at=clock_timestamp(),"
            " business_provided_details=jsonb_build_object('address',%s::text,'email','owner@example.test')"
            " where id=%s",
            (
                lane.case.issuer,
                lane.case.payload["sender"]["companyName"],
                lane.case.payload["sender"]["address"],
                actor.space_id,
            ),
        )
        db.execute(
            "insert into public.business_invoice_setup(space_id,company_id,certificate_rnc,certificate_expires_on)"
            " values (%s,%s,%s,%s)",
            (
                actor.space_id,
                lane.case.company_id,
                lane.case.issuer,
                date(today().year + 1, 12, 31),
            ),
        )
        add_range(
            db,
            actor.space_id,
            lane.case.issuer,
            RangeInput(
                kind="E32",
                authorization_number="test",
                first_number="E320000008001",
                last_number="E320000008010",
            ),
        )
    draft = draft.model_copy(
        update={
            "items": tuple(
                item.model_copy(update={"unit_measure": 43}) for item in draft.items
            )
        }
    )
    saved = store.save_invoice(
        actor, lane.grant, None, InvoiceWrite(data=draft), uuid4().hex
    )
    return store, actor, lane.grant, saved


def make_review(store, actor, grant, saved):
    reviewed = IssueStore(store.pool).review(actor, grant, saved.id, saved.version)
    assert reviewed.representation.number is None
    assert reviewed.representation.verification is None
    assert reviewed.representation.totals.total == "35.40"
    return InvoiceIssue(expected_version=saved.version, digest=reviewed.digest)


@pytest.mark.asyncio
async def test_concurrent_issue_contacts_once_and_webhook_requires_read(ready):
    store, actor, grant, saved = ready
    reviewed = make_review(*ready)
    provider = Fake()
    service = IssueService(IssueStore(store.pool), provider, "synthetic")
    await asyncio.gather(
        *(service.issue(actor, grant, saved.id, reviewed) for _ in range(2))
    )
    assert provider.calls == 1
    with pytest.raises(PermissionError):
        service.authenticate("wrong")
    service.authenticate("synthetic")
    payload = json.dumps(
        {
            "id": provider.document.document_id,
            "type": "invoice",
            "documentNumber": provider.document.number,
            "companyIdentification": provider.document.issuer,
            "legalStatus": "REJECTED",
        }
    ).encode()
    assert await service.callback(payload)
    assert await service.callback(payload)
    assert provider.reads == 2
    invoice = store.invoice(actor, grant, saved.id)
    assert invoice.issuance.state == "accepted"
    assert invoice.issuance.artifacts_ready is False
    assert invoice.issuance.number == "E320000008001"
    with store.pool.connection() as db:
        assert (
            db.execute(
                "select count(*) from public.business_invoice_issue_observations o "
                "join public.business_invoice_issues i on i.id=o.issue_id where i.invoice_id=%s",
                (saved.id,),
            ).fetchone()[0]
            == 2
        )


@pytest.mark.asyncio
async def test_edit_during_review_never_spends_a_number(ready):
    store, actor, grant, saved = ready
    reviewed = make_review(*ready)
    new = store.save_invoice(
        actor,
        grant,
        saved.id,
        InvoiceWrite(
            data=saved.data.model_copy(update={"notes": "synthetic edit"}),
            expected_version=saved.version,
        ),
        uuid4().hex,
    )
    provider = Fake()
    service = IssueService(IssueStore(store.pool), provider, "synthetic")
    with pytest.raises(InvoiceError):
        await service.issue(actor, grant, saved.id, reviewed)
    assert provider.calls == 0
    fresh = make_review(store, actor, grant, new)
    result = await service.issue(actor, grant, saved.id, fresh)
    assert result.issuance.number == "E320000008001"


@pytest.mark.asyncio
async def test_timeout_keeps_number_bound_no_resend_on_repeat(ready):
    store, actor, grant, saved = ready
    reviewed = make_review(*ready)
    provider = Fake(fail=True)
    service = IssueService(IssueStore(store.pool), provider, "synthetic")
    for _ in range(2):
        invoice = await service.issue(actor, grant, saved.id, reviewed)
        assert invoice.issuance.state == "unknown"
        assert invoice.issuance.number == "E320000008001"
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_timed_out_claim_does_not_pin_an_uncorrelated_webhook(ready):
    store, actor, grant, saved = ready
    reviewed = make_review(*ready)
    provider = Fake(fail=True)
    issue_store = IssueStore(store.pool)
    service = IssueService(issue_store, provider, "synthetic")
    await service.issue(actor, grant, saved.id, reviewed)
    raw = json.dumps(
        {
            "id": provider.document.document_id,
            "type": "invoice",
            "documentNumber": provider.document.number,
            "companyIdentification": provider.document.issuer,
            "legalStatus": "ACCEPTED",
        }
    ).encode()
    assert await service.callback(raw)
    checked = issue_store.read_for_reconciliation(actor, grant, saved.id)
    assert provider.calls == provider.reads == 1
    assert checked["state"] == "unknown"
    assert checked["provider_document_id"] is None
