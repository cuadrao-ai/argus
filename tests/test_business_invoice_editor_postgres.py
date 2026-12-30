from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import uuid4

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    CustomerWrite,
    InvoiceDraft,
    InvoiceWrite,
)
from argus.domain.business.invoicing.queries import Query, customers, invoices
from argus.domain.business.invoicing.store import InvoiceError, Store
from psycopg.errors import CheckViolation, InsufficientPrivilege

from tests import invoice_issuance_support as support
from tests import test_business_invoice_editor as unit_fixtures
from tests import test_financial_accounts_postgres as shared

desk = support.desk
users = shared.users
draft = unit_fixtures.draft
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.parametrize("desk", ["rnc"], indirect=True),
]


@pytest.fixture
def editor(desk):
    return Store(desk.pool)


def create(editor, desk, data):
    return editor.save_invoice(
        desk.owner, None, None, InvoiceWrite(data=data), uuid4().hex
    )


def test_reload_partial_draft_keeps_every_field_and_no_customer_side_effect(editor, desk):
    data = InvoiceDraft(
        customer_input=CustomerInput(name="unfinished", email="unfinished"),
        notes="notes",
        instructions="instructions",
        terms="terms",
        currency="EUR",
    )
    saved = create(editor, desk, data)
    reloaded = Store(desk.pool).invoice(desk.owner, None, saved.id)
    assert reloaded == saved
    assert reloaded.data == data
    assert reloaded.amounts is None
    assert reloaded.payment_state == "unknown"
    assert reloaded.outstanding_amount is None
    assert customers(editor, desk.owner, None, Query()).total == 0


def test_dollar_draft_saves_and_reloads_as_a_valid_draft(editor, desk, draft):
    dollar = draft.model_copy(update={"currency": "USD"})
    saved = create(editor, desk, dollar)
    reloaded = Store(desk.pool).invoice(desk.owner, None, saved.id)
    assert reloaded == saved
    assert reloaded.data == dollar
    assert "currency" not in reloaded.field_errors


@pytest.mark.parametrize("target", ["customer", "invoice", "sent_detail", "sent_list"])
def test_read_snapshot_survives_concurrent_committed_save(
    editor, desk, draft, monkeypatch, target
):
    saved = create(editor, desk, draft)
    customer = editor.save_customer(
        desk.owner,
        None,
        None,
        CustomerWrite(data=draft.customer_input),
        uuid4().hex,
    )

    def concurrent_write():
        writer = Store(desk.pool)
        if target == "customer":
            writer.save_customer(
                desk.owner,
                None,
                customer.id,
                CustomerWrite(
                    data=customer.data.model_copy(update={"name": "Changed"}),
                    expected_version=1,
                ),
                uuid4().hex,
            )
        elif target == "invoice":
            writer.save_invoice(
                desk.owner,
                None,
                saved.id,
                InvoiceWrite(
                    data=draft.model_copy(update={"notes": "Changed"}), expected_version=1
                ),
                uuid4().hex,
            )
        else:
            desk.claim(saved)

    original_transaction = editor.transaction

    @contextmanager
    def transaction_after_write(*args, **kwargs):
        with original_transaction(*args, **kwargs) as db:
            # Authorization has established the reader's snapshot and holds its
            # authority locks. Commit a separate writer before reading data rows.
            with ThreadPoolExecutor(max_workers=1) as worker:
                worker.submit(concurrent_write).result(timeout=10)
            yield db

    monkeypatch.setattr(editor, "transaction", transaction_after_write)
    if target == "customer":
        observed = editor.customer(desk.owner, None, customer.id)
        assert observed == customer
        assert Store(desk.pool).customer(desk.owner, None, customer.id).version == 2
    else:
        observed = (
            invoices(editor, desk.owner, None, Query()).items[0]
            if target == "sent_list"
            else editor.invoice(desk.owner, None, saved.id)
        )
        # A list row has fewer fields than one opened invoice.
        shared_fields = set(type(observed).model_fields)
        assert observed.model_dump() == saved.model_dump(include=shared_fields)
        latest = Store(desk.pool).invoice(desk.owner, None, saved.id)
        if target == "invoice":
            assert latest.version == 2
        else:
            assert latest.issuance.state == "sending"


def test_idempotency_and_concurrent_stale_writes_are_separate(editor, desk, draft):
    key = uuid4().hex
    body = InvoiceWrite(data=draft)
    with ThreadPoolExecutor(max_workers=6) as workers:
        saved = list(
            workers.map(
                lambda _: Store(desk.pool).save_invoice(
                    desk.owner, None, None, body, key
                ),
                range(6),
            )
        )
    assert len({item.id for item in saved}) == 1
    with pytest.raises(ActionError, match="idempotency"):
        editor.save_invoice(
            desk.owner,
            None,
            None,
            InvoiceWrite(data=draft.model_copy(update={"notes": "different"})),
            key,
        )

    def write(value):
        try:
            return editor.save_invoice(
                desk.owner,
                None,
                saved[0].id,
                InvoiceWrite(
                    data=draft.model_copy(update={"notes": value}), expected_version=1
                ),
                uuid4().hex,
            )
        except InvoiceError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(write, ["first", "second"]))
    errors = [r for r in results if isinstance(r, InvoiceError)]
    assert len(errors) == 1
    assert errors[0].attempted["data"]["notes"] in {"first", "second"}
    assert errors[0].current_version == 2
    assert editor.invoice(desk.owner, None, saved[0].id).version == 2
    with desk.pool.connection() as db:
        assert (
            db.execute(
                "select count(*) from public.business_invoice_revisions where invoice_id=%s",
                (saved[0].id,),
            ).fetchone()[0]
            == 2
        )


def test_an_invoice_keeps_its_customer_as_saved_and_a_revision_never_changes(
    editor, desk, draft
):
    customer = editor.save_customer(
        desk.owner,
        None,
        None,
        CustomerWrite(data=draft.customer_input),
        uuid4().hex,
    )
    saved = create(editor, desk, draft.model_copy(update={"customer_id": customer.id}))
    editor.save_customer(
        desk.owner,
        None,
        customer.id,
        CustomerWrite(
            data=customer.data.model_copy(update={"name": "Changed"}),
            expected_version=1,
            archived=True,
        ),
        uuid4().hex,
    )
    opened = Store(desk.pool).invoice(desk.owner, None, saved.id)
    assert opened.data.customer_input.name == draft.customer_input.name
    assert opened.amounts.total == "35.40"
    assert opened.delivery_state == "not_sent"
    with pytest.raises(InvoiceError) as refusal:
        desk.reviewed(saved)
    assert refusal.value.field_errors == {"customer_id": "archived"}
    with desk.pool.connection() as db:
        with pytest.raises(CheckViolation), db.transaction():
            db.execute(
                "update public.business_invoice_revisions set data='{}' where id=%s",
                (saved.revision_id,),
            )


def test_cross_business_revocation_and_read_only_fail_before_writes(editor, desk, draft):
    saved = create(editor, desk, draft)
    stranger = TrustedActor(
        actor_id=desk.owner.actor_id, space_id=uuid4(), actor_kind="member"
    )
    with pytest.raises(ActionError):
        editor.invoice(stranger, None, saved.id)
    viewer = desk.role("viewer")
    assert editor.invoice(viewer, None, saved.id).id == saved.id
    with pytest.raises(ActionError):
        editor.save_invoice(viewer, None, None, InvoiceWrite(data=draft), uuid4().hex)
    with desk.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set revoked_at=clock_timestamp()"
            " where space_id=%s and grantee_id=%s",
            (desk.owner.space_id, viewer.actor_id),
        )
    with pytest.raises(ActionError):
        editor.invoice(viewer, None, saved.id)


def test_new_tables_deny_direct_clients(editor, desk, draft):
    create(editor, desk, draft)
    with desk.pool.connection() as db:
        for table in (
            "business_customers",
            "business_invoices",
            "business_invoice_revisions",
            "business_invoice_commands",
        ):
            assert db.execute(
                "select relrowsecurity from pg_class where oid=%s::regclass",
                ("public." + table,),
            ).fetchone()[0]
            for role in ("anon", "authenticated"):
                with pytest.raises(InsufficientPrivilege), db.transaction():
                    db.execute("set local role " + role)
                    db.execute("select * from public." + table)


def test_closed_business_denies_every_editor_boundary(editor, desk, draft):
    from argus.domain.business.lifecycle import PostgresBusinessLifecycle

    saved = create(editor, desk, draft)
    with desk.pool.connection() as db:
        name = db.execute(
            "select name from public.spaces where id=%s", (desk.owner.space_id,)
        ).fetchone()[0]
    PostgresBusinessLifecycle(desk.pool).close(
        owner_id=str(desk.owner.actor_id),
        space_id=str(desk.owner.space_id),
        confirmation=name,
        idempotency_key=uuid4().hex,
    )
    calls = [
        lambda: editor.invoice(desk.owner, None, saved.id),
        lambda: invoices(editor, desk.owner, None, Query()),
        lambda: create(editor, desk, draft),
    ]
    for call in calls:
        with pytest.raises(ActionError):
            call()


def test_foreign_customer_is_not_linkable(editor, desk, draft, users):
    from psycopg.types.json import Jsonb

    from tests.test_business_spaces_migration_postgres import space

    with desk.pool.connection() as db:
        other_business = space(db, users["other"])
        other_customer = db.execute(
            "insert into public.business_customers(space_id,data) values(%s,%s) returning id",
            (other_business, Jsonb(draft.customer_input.model_dump(mode="json"))),
        ).fetchone()[0]
    with pytest.raises(ActionError, match="business_record_not_found"):
        create(editor, desk, draft.model_copy(update={"customer_id": other_customer}))
