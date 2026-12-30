"""What a send shows in the invoice list, the customer list and the editor."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import timedelta
from typing import get_args
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business.contracts.invoicing import CustomerWrite, InvoiceWrite
from argus.domain.business.invoicing.issuance_policy import STAGES, SendState, Stage
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.queries import Query, customers, invoices
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.ledger import today

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FIRST, FakeFiscalService, invoice_draft

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]

LEGAL = {"processing": "FINISHED", "sequence_consumed": True}
#: What the service answers, and the state and stage that the send then has.
SENDS = {
    "sending": (None, "processing"),
    "waiting": ({}, "processing"),
    "accepted": (LEGAL | {"legal": "ACCEPTED"}, "issued"),
    "accepted_conditional": (LEGAL | {"legal": "ACCEPTED_WITH_OBSERVATIONS"}, "issued"),
    "rejected": (LEGAL | {"legal": "REJECTED"}, "rejected"),
    "unknown": (FiscalProviderError("transport_uncertain"), "uncertain"),
    "not_sent": (FiscalProviderError("provider_refused", no_document=True), "draft"),
}
LIVE = ("sending", "waiting", "accepted", "accepted_conditional", "unknown")
NAME = "Café Horizonte"


async def test_every_state_has_one_stage():
    assert set(SENDS) == set(get_args(SendState))
    assert {state: stage for state, (_, stage) in SENDS.items()} == STAGES
    assert set(STAGES.values()) == set(get_args(Stage))


def listed(desk, **query):
    return invoices(desk.store, desk.owner, None, Query(**query))


async def sent(desk, state, saved=None):
    saved = saved or desk.save()
    answer, _ = SENDS[state]
    if answer is None:
        desk.claim(saved)
    else:
        await desk.service(FakeFiscalService(answer)).issue(
            desk.owner, None, saved.id, desk.reviewed(saved)
        )
    assert desk.latest(saved)["state"] == state
    return saved


def buyer(desk):
    return desk.store.save_customer(
        desk.owner,
        None,
        None,
        CustomerWrite(data=invoice_draft().customer_input),
        uuid4().hex,
    )


@pytest.mark.parametrize("state", SENDS)
async def test_the_list_and_the_editor_show_the_last_send(desk, state):
    customer = buyer(desk)
    saved = desk.save(invoice_draft(customer_id=customer.id))
    before = listed(desk)
    assert (before.items[0].issuance, before.stage_counts) == (None, {"draft": 1})
    assert saved.stage == before.items[0].stage == "draft"
    await sent(desk, state, saved)
    stage = SENDS[state][1]
    to_resolve = int(stage in ("rejected", "uncertain"))
    page = listed(desk)
    (item,) = page.items
    assert (item.issuance.state, item.issuance.number) == (state, FIRST["E32"])
    assert page.stage_counts == {stage: 1} | ({"to_resolve": 1} if to_resolve else {})
    billed = [(row.currency, row.billed) for row in page.summaries]
    assert billed == ([("DOP", saved.amounts.total)] if stage == "issued" else [])
    assert listed(desk, stage=stage, search=FIRST["E32"]).total == int(stage != "draft")
    assert listed(desk, stage="to_resolve").total == to_resolve
    (row,) = customers(desk.store, desk.owner, None, Query()).items
    assert (row.last_invoice and row.last_invoice.number) == (
        FIRST["E32"] if stage == "issued" else None
    )
    opened = desk.store.invoice(desk.owner, None, saved.id)
    assert (opened.issuance.state, opened.issuance.number) == (state, FIRST["E32"])
    assert opened.stage == item.stage == stage
    assert opened.issuance.representation.totals.total == saved.amounts.total


@pytest.mark.parametrize(
    ("typed", "found"),
    [
        ("cafe", True),
        ("CAFÉ HORIZONTE", True),
        ("mediodia", True),
        ("0008001", True),
        ("e32 0000 008001", True),
        ("E320000008002", False),
        ("10%", True),
        ("c%e", False),
        ("caf_", False),
    ],
)
async def test_the_invoice_search_reads_what_a_person_sees(desk, typed, found):
    """As the customer list reads a name: no case and no accents, and each mark is
    text. The number is its letters and digits, and never the hidden ID."""
    customer = invoice_draft().customer_input.model_copy(update={"name": NAME})
    draft = invoice_draft(customer_input=customer, notes="Al mediodía, 10% menos")
    saved = await sent(desk, "accepted", desk.save(draft))
    assert listed(desk, search=typed).total == int(found)
    assert listed(desk, search=str(saved.id)).total == 0


@pytest.mark.parametrize("state", ["rejected", "not_sent"])
async def test_the_row_of_a_corrected_invoice_shows_the_send_that_counts(desk, state):
    """What the DGII rejected stays on the row while the draft is corrected. A send
    that did not go out leaves the saved draft. The filters read what the row shows."""
    first, before = invoice_draft(), today() - timedelta(days=40)
    saved = await sent(desk, state, desk.save(first))
    change = {
        "customer_input": first.customer_input.model_copy(update={"name": NAME}),
        "currency": "USD",
        "issued_on": before.isoformat(),
        "due_on": before.isoformat(),
        "payment_type": "credit",
        "items": (first.items[0].model_copy(update={"price": "99"}),),
    }
    corrected = desk.save(invoice_draft(**change), saved)
    rejected = {
        "number": FIRST["E32"],
        "customer_name": first.customer_input.name,
        "issued_on": first.issued_on,
        "due_on": None,
        "total": saved.amounts.total,
        "currency": "DOP",
    }
    typed = {
        "number": None,
        "customer_name": NAME,
        "issued_on": before.isoformat(),
        "due_on": before.isoformat(),
        "total": corrected.amounts.total,
        "currency": "USD",
    }
    assert typed["total"] != rejected["total"]
    keeps = state == "rejected"
    (item,) = listed(desk).items
    opened = desk.store.invoice(desk.owner, None, saved.id)
    rows = [answer.row.model_dump() for answer in (item, opened, corrected)]
    assert rows == [rejected if keeps else typed] * 3
    assert item.data == opened.data == corrected.data
    found = {
        "search": listed(desk, search=first.customer_input.name).total,
        "currency": listed(desk, currency="DOP").total,
        "date_from": listed(desk, date_from=today()).total,
    }
    assert found == dict.fromkeys(found, int(keeps))
    left = {
        "search": listed(desk, search="horizonte").total,
        "currency": listed(desk, currency="USD").total,
        "date_to": listed(desk, date_to=before).total,
    }
    assert left == dict.fromkeys(left, int(not keeps))
    counted = listed(desk, date_to=before).stage_counts
    assert counted == ({} if keeps else {"draft": 1})


async def test_to_resolve_is_every_rejected_or_uncertain_invoice(desk):
    saved = {state: await sent(desk, state) for state in SENDS}
    page = listed(desk, stage="to_resolve")
    found = {item.id for item in page.items}
    assert found == {saved["rejected"].id, saved["unknown"].id}
    assert page.total == 2
    assert page.stage_counts == {
        "draft": 1,
        "issued": 2,
        "processing": 2,
        "rejected": 1,
        "uncertain": 1,
        "to_resolve": 2,
    }
    assert listed(desk, search="no match").stage_counts == page.stage_counts


@pytest.mark.parametrize("state", SENDS)
async def test_only_an_invoice_with_no_live_send_can_be_edited(desk, state):
    saved = await sent(desk, state)
    if state not in LIVE:
        assert desk.save(invoice_draft(notes="Corregida"), saved).version == 2
        return
    with pytest.raises(InvoiceError) as refusal:
        desk.save(invoice_draft(notes="Corregida"), saved)
    assert refusal.value.code == "invoice_already_prepared"
    assert refusal.value.current_version == 1
    assert listed(desk).items[0].version == 1


async def test_the_list_shows_the_newest_send_of_a_corrected_invoice(desk):
    saved = await sent(desk, "rejected")
    corrected = desk.save(invoice_draft(notes="Corregida"), saved)
    assert listed(desk).stage_counts == {"rejected": 1, "to_resolve": 1}
    await sent(desk, "accepted", corrected)
    page = listed(desk)
    assert page.stage_counts == {"issued": 1}
    assert page.items[0].issuance.number == f"E32{int(FIRST['E32'][3:]) + 1:010d}"


@pytest.mark.parametrize(
    ("state", "lacks", "inside"),
    [
        (
            None,
            ["stage", "row", "taxable", "exempt", "tax_buckets"],
            ["line_amounts", "0", "tax"],
        ),
        ("rejected", ["row"], ["issuance", "representation"]),
    ],
)
async def test_a_save_repeated_after_a_new_version_of_the_app_still_answers(
    desk, state, lacks, inside
):
    """Its saved answer can be older than the facts that an invoice has now: it
    lacks the newer ones, also inside its send, and still holds one that no answer
    has any more. The invoice then answers as it is, with what the DGII rejected."""
    first = invoice_draft()
    before = await sent(desk, state, desk.save(first)) if state else None
    typed = first.customer_input.model_copy(update={"name": NAME})
    body = InvoiceWrite(
        data=invoice_draft(customer_input=typed),
        expected_version=before and before.version,
    )
    save = (desk.owner, None, before and before.id, body, uuid4().hex)
    saved = desk.store.save_invoice(*save)
    assert saved.row.customer_name == (first.customer_input.name if state else NAME)
    with psycopg.connect(shared.DSN) as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.business_invoice_commands set result="
            "((result-%s::text[])#-%s::text[])"
            "||'{\"fiscal_blockers\":[]}'::jsonb where command_key=%s",
            (lacks, inside, save[-1]),
        )
    assert desk.store.save_invoice(*save) == saved


TRIED = """
with made as (
  insert into public.business_fiscal_operations(space_id,document_key,account_key,
    company_id,issuer,kind,number,case_data,payload_digest,prepared_actor,approved_actor,
    contact_token,contacted_at,provider_id)
  select space_id,'invoice:'||id,'synthetic',%s,%s,'E32',%s,
    jsonb_build_object('case_id','synthetic','invoice_id',id),repeat('b',64),'{}','{}',
    gen_random_uuid(),clock_timestamp(),md5(id::text)
  from public.business_invoices where id=%s returning id,space_id,case_data
), evidence as (
  insert into public.business_fiscal_observations(space_id,operation_id,event_digest,
    source,disposition,evidence)
  select space_id,id,encode(sha256((id::text||n)::bytea),'hex'),'poll','applied',
    jsonb_build_object('source','poll','processing','FINISHED','legal','ACCEPTED')
  from made cross join generate_series(1,2) n
)
update public.business_invoices i set operation_id=made.id,issue_snapshot='{}'
 from made where i.id=(made.case_data->>'invoice_id')::uuid
"""


def tried(desk, number: str, saved=None):
    """An invoice that the first trial sent."""
    saved = saved or desk.save()
    with desk.pool.connection() as db:
        db.execute(TRIED, (desk.company, desk.issuer, number, saved.id))
    return saved


@pytest.fixture
def statements(desk, monkeypatch):
    """Every statement that a list sends."""
    statements = []
    transaction = type(desk.store).transaction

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

    monkeypatch.setattr(type(desk.store), "transaction", counted)
    return statements


async def test_neither_list_reads_once_per_row(desk, statements):
    customer = buyer(desk)
    states = iter(("accepted", "rejected", "unknown", "not_sent", "waiting"))
    for rows in (1, 5):
        while listed(desk).total < rows:
            await sent(
                desk, next(states), desk.save(invoice_draft(customer_id=customer.id))
            )
        statements.clear()
        assert len(listed(desk).items) == rows
        assert len(statements) == 2
        statements.clear()
        listed(desk, stage="to_resolve")
        assert len(statements) == 2
        for search, total in (("", 1), ("cliente", 1), ("809", 0)):
            statements.clear()
            page = customers(desk.store, desk.owner, None, Query(search=search))
            assert (page.total, len(statements)) == (total, 2)
            folds = any("business_search" in statement for statement in statements)
            assert folds is bool(search)


def takes_a_sent_copy(desk, statement: str) -> bool:
    """Whether the plan of this statement takes the copy of a send out of its row."""
    slots = iter(range(1, statement.count("%s") + 1))
    numbered = re.sub("%s", lambda _: f"${next(slots)}", statement)
    plan = desk.one("explain (verbose, generic_plan, format json) " + numbered)
    return "representation" in json.dumps(plan)


async def test_the_customer_list_takes_no_sent_copy(desk, statements):
    """Its last invoice shares the join of the invoice list, which reads a rejected copy."""
    customer = buyer(desk)
    await sent(desk, "rejected", desk.save(invoice_draft(customer_id=customer.id)))
    statements.clear()
    listed(desk)
    customers(desk.store, desk.owner, None, Query())
    rows, _, _, people = statements
    assert [takes_a_sent_copy(desk, each) for each in (rows, people)] == [True, False]


async def test_the_operations_of_the_first_trial_are_one_read(desk, statements):
    desk.save()
    for rows in range(1, 4):
        saved = tried(desk, f"E32{rows:010d}")
        statements.clear()
        page = listed(desk)
        assert len(statements) == 3
        states = [item.operation and item.operation.state.legal for item in page.items]
        assert states == ["ACCEPTED"] * rows + [None]
        opened = desk.store.invoice(desk.owner, None, saved.id)
        assert opened.operation == page.items[0].operation
        assert opened.stage == "issued"
        assert [item.stage for item in page.items] == ["issued"] * rows + ["draft"]
        assert page.stage_counts == {"draft": 1, "issued": rows}


async def test_a_refused_send_does_not_hide_what_the_first_trial_sent(desk):
    saved = tried(desk, "E320000000001", await sent(desk, "not_sent"))
    assert listed(desk).stage_counts == {"issued": 1}
    assert desk.store.invoice(desk.owner, None, saved.id).stage == "issued"


async def test_a_draft_saved_with_other_totals_is_saved_again_before_it_is_sent(desk):
    saved = desk.save()
    with psycopg.connect(shared.DSN) as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.business_invoice_revisions"
            ' set amounts=amounts||\'{"total":"35.41"}\' where invoice_id=%s',
            (saved.id,),
        )
    with pytest.raises(InvoiceError) as refusal:
        IssueStore(desk.pool).review(desk.owner, None, saved.id, saved.version)
    assert refusal.value.code == "invoice_totals_version_changed"
    assert desk.reviewed(desk.save(saved=saved)).expected_version == 2
