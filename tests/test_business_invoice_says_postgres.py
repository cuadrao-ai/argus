"""What an invoice says on real Postgres: the names of the Business, and what went out."""

from __future__ import annotations

import pytest

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FakeFiscalService, invoice_draft
from tests.test_business_invoice_issuance_postgres import ACCEPTED, REJECTED, send

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]


@pytest.mark.parametrize(
    "listed",
    ["Colmado de prueba", None, False],
    ids=["trade name", "no trade name", "not on the list"],
)
async def test_an_invoice_names_the_business_as_the_dgii_list_does(desk, listed):
    with desk.pool.connection() as db:
        db.execute(
            "update public.spaces set name='Nombre en la app' where id=%s",
            (desk.owner.space_id,),
        )
        if listed is not False:
            db.execute(
                "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
                " values (%s, 'RAZON SOCIAL DE PRUEBA SRL', %s, 'ACTIVO', current_date)",
                (desk.issuer, listed),
            )
    provider = FakeFiscalService(ACCEPTED)
    try:
        _, row = await send(desk, provider)
    finally:
        with desk.pool.connection() as db:
            db.execute("delete from public.dgii_rnc where rnc=%s", (desk.issuer,))
    ((_, payload),) = provider.sent
    assert payload["sender"].get("tradename") == (listed or None)
    assert row["representation"]["seller"]["trade_name"] == (listed or "")
    assert (payload["sender"]["rnc"], row["issuer"]) == (desk.issuer, desk.issuer)
    assert "Nombre en la app" not in f"{payload}{row['representation']}"


async def test_a_corrected_invoice_still_says_what_went_out(desk):
    first = invoice_draft(notes="Enviada", terms="Contado", instructions="Pagar en caja")
    saved, _ = await send(desk, FakeFiscalService(REJECTED), desk.save(first))
    buyer = first.customer_input.model_copy(update={"email": "otro@example.test"})
    desk.save(invoice_draft(notes="Corregida", customer_input=buyer), saved)
    shown = desk.store.invoice(desk.owner, None, saved.id)
    assert (shown.data.notes, shown.data.terms) == ("Corregida", "")
    assert shown.data.customer_input.email == "otro@example.test"
    assert shown.issuance.texts.model_dump() == {
        "customer_email": "cliente@example.test",
        "notes": "Enviada",
        "terms": "Contado",
        "instructions": "Pagar en caja",
    }
