"""The customer list and customer saves against real Postgres."""

from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

import pytest
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    CustomerWrite,
    InvoiceWrite,
)
from argus.domain.business.invoicing.preparation import prepare
from argus.domain.business.invoicing.queries import Query, customers
from argus.domain.business.invoicing.store import InvoiceError
from psycopg.types.json import Jsonb

from tests import test_business_invoice_editor as unit_fixtures
from tests import test_business_invoice_editor_postgres as editor_fixtures
from tests import test_financial_accounts_postgres as shared
from tests.fiscal import conftest as fiscal_fixtures

case_factory = fiscal_fixtures.case_factory
lane = fiscal_fixtures.lane
users = fiscal_fixtures.users
draft = unit_fixtures.draft
editor = editor_fixtures.editor
pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


def save(editor, lane, data, customer=None):
    return editor.save_customer(
        lane.owner,
        lane.grant,
        customer.id if customer else None,
        CustomerWrite(data=data, expected_version=customer.version if customer else None),
        uuid4().hex,
    )


def listed(editor, lane):
    page = customers(editor, lane.owner, lane.grant, Query())
    return {item.data.name: item.last_invoice for item in page.items}


@pytest.mark.asyncio
async def test_the_list_carries_each_customers_last_issued_invoice(editor, lane, draft):
    buyer = save(editor, lane, draft.customer_input)
    save(editor, lane, CustomerInput(name="Sin facturas"))

    def invoice(issued_on):
        data = draft.model_copy(update={"customer_id": buyer.id, "issued_on": issued_on})
        return editor.save_invoice(
            lane.owner, lane.grant, None, InvoiceWrite(data=data), uuid4().hex
        )

    issued = invoice("2026-10-26")
    invoice("2026-11-20")
    assert listed(editor, lane) == {buyer.data.name: None, "Sin facturas": None}
    operation = prepare(
        editor, lane.service, lane.owner, lane.grant, issued.id, 1
    ).operation
    assert listed(editor, lane)[buyer.data.name] is None
    await lane.service.submit(
        lane.owner, lane.grant, operation.id, operation.payload_digest
    )
    found = listed(editor, lane)
    assert found["Sin facturas"] is None
    assert found[buyer.data.name].model_dump() == {
        "number": operation.number,
        "issued_on": "2026-10-26",
    }
    lane.store.record(operation.id, lane.provider.event("callback", legal="REJECTED"))
    assert listed(editor, lane)[buyer.data.name] is None


def test_the_list_reads_every_last_invoice_in_the_page_query(editor, lane, monkeypatch):
    for number in range(3):
        save(editor, lane, CustomerInput(name=f"Cliente {number}"))
    statements = []
    transaction = editor.transaction

    class Counted:
        def __init__(self, db):
            self.db = db

        def execute(self, *args):
            statements.append(args[0])
            return self.db.execute(*args)

    @contextmanager
    def counted(*args, **kwargs):
        with transaction(*args, **kwargs) as db:
            yield Counted(db)

    monkeypatch.setattr(editor, "transaction", counted)
    assert len(listed(editor, lane)) == 3
    assert len(statements) == 2


def test_a_save_returns_the_phone_and_tax_id_in_their_saved_form(editor, lane):
    typed = CustomerInput(name="Cliente", phone="809-555-0142", tax_id="131-11122-2")
    saved = save(editor, lane, typed)
    assert (saved.data.phone, saved.data.tax_id) == ("+1 809 555 0142", "131111222")
    with pytest.raises(InvoiceError) as caught:
        save(editor, lane, saved.data.model_copy(update={"phone": "416 555 0142"}), saved)
    assert caught.value.field_errors == {"phone": "phone_region"}


def test_a_customer_saved_before_a_rule_opens_and_saves_unchanged(editor, lane):
    customer = save(editor, lane, CustomerInput(name="Cliente"))
    older = customer.data.model_copy(update={"phone": "ext 42", "email": "ana@tienda"})
    with lane.store.pool.connection() as db:
        db.execute(
            "update public.business_customers set data=%s where id=%s",
            (Jsonb(older.model_dump(mode="json")), customer.id),
        )
    opened = editor.customer(lane.owner, lane.grant, customer.id)
    assert opened.data == older
    renamed = older.model_copy(update={"name": "Cliente nuevo"})
    assert save(editor, lane, renamed, opened).data == renamed
