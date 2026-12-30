"""The customer list and customer saves against real Postgres."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from argus.domain.business.contracts.invoicing import CustomerInput, CustomerWrite
from argus.domain.business.invoicing.queries import Query, customers
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.ledger import today
from psycopg.types.json import Jsonb

from tests import invoice_issuance_support as support
from tests import test_business_invoice_editor_postgres as editor_fixtures
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FakeFiscalService, invoice_draft
from tests.test_business_spaces_migration_postgres import space

desk = support.desk
users = shared.users
editor = editor_fixtures.editor
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.parametrize("desk", ["rnc"], indirect=True),
]
DECIDED = {"processing": "FINISHED", "sequence_consumed": True}
ACCEPTED, REJECTED = DECIDED | {"legal": "ACCEPTED"}, DECIDED | {"legal": "REJECTED"}


def save(editor, desk, data, customer=None):
    return editor.save_customer(
        desk.owner,
        None,
        customer.id if customer else None,
        CustomerWrite(data=data, expected_version=customer.version if customer else None),
        uuid4().hex,
    )


def listed(editor, desk):
    page = customers(editor, desk.owner, None, Query())
    return {item.data.name: item.last_invoice for item in page.items}


async def issue(desk, customer, issued_on, answer) -> tuple[str, str]:
    """One answered invoice of the customer, with its number and its date. Its
    older version names the same customer on another day."""
    first = desk.save(invoice_draft(customer_id=customer.id))
    dated = {"issued_on": issued_on.isoformat(), "due_on": issued_on.isoformat()}
    saved = desk.save(invoice_draft(customer_id=customer.id, **dated), first)
    await desk.service(FakeFiscalService(answer)).issue(
        desk.owner, None, saved.id, desk.reviewed(saved)
    )
    return desk.latest(saved)["number"], dated["issued_on"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sends", "expected"),
    [
        pytest.param(
            [(1, ACCEPTED), (7, ACCEPTED)],
            0,
            id="the newest date wins over a higher number",
        ),
        pytest.param(
            [(1, ACCEPTED), (1, ACCEPTED)], 1, id="one date is settled by the number"
        ),
        pytest.param(
            [(7, ACCEPTED), (1, REJECTED)],
            0,
            id="a rejected one gives way to the one before it",
        ),
        pytest.param([(1, REJECTED)], None, id="only rejected ones leave nothing"),
    ],
)
async def test_the_last_invoice_is_the_newest_one_still_issued(
    editor, desk, sends, expected
):
    buyer = save(editor, desk, CustomerInput(name="Colmado"))
    save(editor, desk, CustomerInput(name="Sin facturas"))
    assert listed(editor, desk) == {"Colmado": None, "Sin facturas": None}
    issued = [
        await issue(desk, buyer, today() - timedelta(days=days), answer)
        for days, answer in sends
    ]
    found = listed(editor, desk)
    assert found["Sin facturas"] is None
    last = found["Colmado"]
    assert (last and (last.number, last.issued_on)) == (
        None if expected is None else issued[expected]
    )


def test_the_list_reads_every_last_invoice_in_the_page_query(editor, desk, monkeypatch):
    for number in range(3):
        save(editor, desk, CustomerInput(name=f"Cliente {number}"))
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
    assert len(listed(editor, desk)) == 3
    assert len(statements) == 2


LUNA = CustomerInput(name="Ferretería Luna", phone="809-555-0142")
SOL = CustomerInput(name="Colmado Sol", phone="829-444-0199")


def found(editor, desk, search, *, archived=False):
    page = customers(editor, desk.owner, None, Query(search=search), archived)
    assert page.total == len(page.items)
    return [item.data.name for item in page.items]


@pytest.mark.parametrize(
    "search",
    ["ferreteria", "FERRETERÍA LUNA", " ria  lu ", "809 555", "8095550142", "+1 809"],
)
def test_a_customer_is_found_by_name_or_by_phone(editor, desk, search):
    for customer in (LUNA, SOL):
        save(editor, desk, customer)
    assert found(editor, desk, search) == [LUNA.name]


@pytest.mark.parametrize("search", ["80", "+1 8", "tel 809", "555 0143", "%", "_", "´"])
def test_a_search_that_names_nobody_finds_nobody(editor, desk, search):
    """A phone needs 3 digits and no letters, and nothing in a search is special."""
    save(editor, desk, LUNA)
    assert found(editor, desk, search) == []


def test_digits_find_a_phone_and_a_name(editor, desk):
    for customer in (LUNA, SOL, CustomerInput(name="Taller 809")):
        save(editor, desk, customer)
    assert found(editor, desk, "809") == [LUNA.name, "Taller 809"]


@pytest.mark.parametrize("search", ["", "  "])
def test_a_blank_search_lists_everybody(editor, desk, search):
    for customer in (LUNA, SOL, CustomerInput(name="Sin teléfono")):
        save(editor, desk, customer)
    assert found(editor, desk, search) == [SOL.name, LUNA.name, "Sin teléfono"]


@pytest.mark.parametrize("search", ["ferreteria", "809 555"])
def test_a_search_stays_in_its_business_and_its_archive(editor, desk, users, search):
    customer = save(editor, desk, LUNA)
    with desk.pool.connection() as db:
        db.execute(
            "insert into public.business_customers(space_id,data) values(%s,%s)",
            (space(db, users["other"]), Jsonb(LUNA.model_dump(mode="json"))),
        )
    assert found(editor, desk, search) == [LUNA.name]
    assert found(editor, desk, search, archived=True) == []
    archive = CustomerWrite(
        data=customer.data, archived=True, expected_version=customer.version
    )
    editor.save_customer(desk.owner, None, customer.id, archive, uuid4().hex)
    assert found(editor, desk, search) == []
    assert found(editor, desk, search, archived=True) == [LUNA.name]


def test_a_save_returns_the_phone_and_tax_id_in_their_saved_form(editor, desk):
    typed = CustomerInput(name="Cliente", phone="809-555-0142", tax_id="131-11122-2")
    saved = save(editor, desk, typed)
    assert (saved.data.phone, saved.data.tax_id) == ("+1 809 555 0142", "131111222")
    with pytest.raises(InvoiceError) as caught:
        save(editor, desk, saved.data.model_copy(update={"phone": "416 555 0142"}), saved)
    assert caught.value.field_errors == {"phone": "phone_region"}


def test_a_customer_saved_before_a_rule_opens_and_saves_unchanged(editor, desk):
    customer = save(editor, desk, CustomerInput(name="Cliente"))
    older = customer.data.model_copy(update={"phone": "ext 42", "email": "ana@tienda"})
    with desk.pool.connection() as db:
        db.execute(
            "update public.business_customers set data=%s where id=%s",
            (Jsonb(older.model_dump(mode="json")), customer.id),
        )
    opened = editor.customer(desk.owner, None, customer.id)
    assert opened.data == older
    renamed = older.model_copy(update={"name": "Cliente nuevo"})
    assert save(editor, desk, renamed, opened).data == renamed
