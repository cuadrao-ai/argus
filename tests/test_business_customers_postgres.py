"""The customer list and customer saves against real Postgres."""

from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    CustomerWrite,
    InvoiceWrite,
)
from argus.domain.business.fiscal_sandbox.preparation import prepare
from argus.domain.business.invoicing.queries import Query, customers
from argus.domain.business.invoicing.store import InvoiceError
from psycopg.types.json import Jsonb

from tests import test_business_invoice_editor as unit_fixtures
from tests import test_business_invoice_editor_postgres as editor_fixtures
from tests import test_financial_accounts_postgres as shared
from tests.fiscal import conftest as fiscal_fixtures
from tests.test_business_spaces_migration_postgres import space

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


def issue(lane, customer, number, issued_on, *, legal="ACCEPTED", versions=1):
    """One answered invoice whose older versions still name the same customer."""
    with psycopg.connect(shared.DSN) as db:
        space, operation, invoice = lane.owner.space_id, uuid4(), uuid4()
        db.execute(
            "insert into public.business_fiscal_operations(id,space_id,document_key,account_key,company_id,issuer,kind,number,case_data,payload_digest,prepared_actor) values(%s,%s,%s,'a','c','131111222','E32',%s,'{}',repeat('a',64),'{}')",
            (operation, space, str(operation), number),
        )
        db.execute(
            "insert into public.business_fiscal_observations(space_id,operation_id,event_digest,source,disposition,evidence) values(%s,%s,%s,'callback','applied',%s)",
            (space, operation, operation.hex * 2, Jsonb({"legal": legal})),
        )
        db.execute(
            "insert into public.business_invoices(id,space_id,operation_id,issue_snapshot,version) values(%s,%s,%s,'{}',%s)",
            (invoice, space, operation, versions),
        )
        for version in range(1, versions + 1):
            dated = issued_on if version == versions else "2026-12-01"
            db.execute(
                "insert into public.business_invoice_revisions(space_id,invoice_id,version,customer_id,data,amounts) values(%s,%s,%s,%s,%s,'{}')",
                (
                    space,
                    invoice,
                    version,
                    customer.id,
                    Jsonb({"issued_on": dated, "due_on": issued_on}),
                ),
            )


@pytest.mark.parametrize(
    ("invoices", "expected"),
    [
        pytest.param(
            [("E320000000009", "2026-10-20"), ("E320000000003", "2026-10-26")],
            ("E320000000003", "2026-10-26"),
            id="the newest date wins over a higher number",
        ),
        pytest.param(
            [("E320000000003", "2026-10-26"), ("E320000000004", "2026-10-26")],
            ("E320000000004", "2026-10-26"),
            id="one date is settled by the number",
        ),
        pytest.param(
            [
                ("E320000000003", "2026-10-20"),
                ("E320000000004", "2026-10-26", "REJECTED"),
            ],
            ("E320000000003", "2026-10-20"),
            id="a rejected one gives way to the one before it",
        ),
        pytest.param(
            [("E320000000003", "2026-10-26", "REJECTED")],
            None,
            id="only rejected ones leave nothing",
        ),
    ],
)
def test_the_last_invoice_is_the_newest_one_still_issued(
    editor, lane, invoices, expected
):
    buyer = save(editor, lane, CustomerInput(name="Colmado"))
    for number, issued_on, *legal in invoices:
        issue(
            lane, buyer, number, issued_on, legal=(legal or ["ACCEPTED"])[0], versions=2
        )
    found = listed(editor, lane)["Colmado"]
    assert (found and (found.number, found.issued_on)) == expected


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


LUNA = CustomerInput(name="Ferretería Luna", phone="809-555-0142")
SOL = CustomerInput(name="Colmado Sol", phone="829-444-0199")


def found(editor, lane, search, *, archived=False):
    page = customers(editor, lane.owner, lane.grant, Query(search=search), archived)
    assert page.total == len(page.items)
    return [item.data.name for item in page.items]


@pytest.mark.parametrize(
    "search",
    ["ferreteria", "FERRETERÍA LUNA", " ria  lu ", "809 555", "8095550142", "+1 809"],
)
def test_a_customer_is_found_by_name_or_by_phone(editor, lane, search):
    for customer in (LUNA, SOL):
        save(editor, lane, customer)
    assert found(editor, lane, search) == [LUNA.name]


@pytest.mark.parametrize("search", ["80", "+1 8", "tel 809", "555 0143", "%", "_", "´"])
def test_a_search_that_names_nobody_finds_nobody(editor, lane, search):
    """A phone needs 3 digits and no letters, and nothing in a search is special."""
    save(editor, lane, LUNA)
    assert found(editor, lane, search) == []


def test_digits_find_a_phone_and_a_name(editor, lane):
    for customer in (LUNA, SOL, CustomerInput(name="Taller 809")):
        save(editor, lane, customer)
    assert found(editor, lane, "809") == [LUNA.name, "Taller 809"]


@pytest.mark.parametrize("search", ["", "  "])
def test_a_blank_search_lists_everybody(editor, lane, search):
    for customer in (LUNA, SOL, CustomerInput(name="Sin teléfono")):
        save(editor, lane, customer)
    assert found(editor, lane, search) == [SOL.name, LUNA.name, "Sin teléfono"]


@pytest.mark.parametrize("search", ["ferreteria", "809 555"])
def test_a_search_stays_in_its_business_and_its_archive(editor, lane, users, search):
    customer = save(editor, lane, LUNA)
    with lane.store.pool.connection() as db:
        db.execute(
            "insert into public.business_customers(space_id,data) values(%s,%s)",
            (space(db, users["other"]), Jsonb(LUNA.model_dump(mode="json"))),
        )
    assert found(editor, lane, search) == [LUNA.name]
    assert found(editor, lane, search, archived=True) == []
    archive = CustomerWrite(
        data=customer.data, archived=True, expected_version=customer.version
    )
    editor.save_customer(lane.owner, lane.grant, customer.id, archive, uuid4().hex)
    assert found(editor, lane, search) == []
    assert found(editor, lane, search, archived=True) == [LUNA.name]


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
