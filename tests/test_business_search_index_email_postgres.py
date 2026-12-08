"""Over HTTP on the real app, Auth and Postgres: an email, its attachment and
its sender rule are found from the Business search index, and the index still
equals its projection after a trigger blanks the delivery and a row is deleted."""

from __future__ import annotations

import asyncio
import json
from email.message import EmailMessage
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import search_index
from argus.domain.business.search import parse

from tests import test_financial_accounts_postgres as shared
from tests.business.test_business_api import RECEIPT
from tests.business.test_business_email_api import WEBHOOK, signed
from tests.test_business_reading_setting_postgres import (  # noqa: F401
    API,
    _email_runtime,
    pytestmark,
    web,
)
from tests.test_business_search_groups_postgres import _groups


def _message(n: int) -> bytes:
    message = EmailMessage()
    message["From"] = "proveedor@example.test"
    message["Subject"] = f"Factura {n}"
    message.set_content("Adjunto la factura.")
    message.add_attachment(
        RECEIPT + bytes([n]),
        maintype="image",
        subtype="png",
        filename=f"forwarded-{n}.png",
    )
    return message.as_bytes()


def _find(world, q: str) -> dict[str, search_index.Group]:  # noqa: ANN001
    with psycopg.connect(shared.DSN) as db:
        return search_index.find(db, world.alice.space_id, parse(q), limit=20)


def test_emails_and_senders_follow_their_owners_through_a_cascade(
    web,  # noqa: ANN001, F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, route = _email_runtime(web, monkeypatch, _message(1))
    body = json.dumps(
        {
            "type": "email.received",
            "data": {"email_id": str(uuid4()), "to": [route.recipient]},
        }
    ).encode()
    received = web.client.post(WEBHOOK, content=body, headers=signed(body))
    assert received.status_code == 202, received.text
    assert asyncio.run(runtime.next())
    with psycopg.connect(shared.DSN) as db:
        assert search_index.drift(db) == 0

    found = _find(web, "factura")
    [delivery] = found["email_deliveries"].rows
    # The email kept whole is its delivery; only the attachment is a document.
    assert found["documents"].total == 0
    [attachment] = _find(web, "forwarded")["documents"].rows
    [sender] = _find(web, "proveedor@example.test")["email_senders"].rows

    # The HTTP reader returns the original only as a delivery, never a document.
    shown = _groups(web, "factura")
    assert "documents" not in shown
    assert [row["id"] for row in shown["email_deliveries"]["rows"]] == [
        delivery.record_id
    ]
    with monkeypatch.context() as off:
        off.setattr("argus.api.email_intake.webhook_enabled", lambda: False)
        assert _groups(web, "factura") == {}
        assert _groups(web, "proveedor@example.test") == {}

    with psycopg.connect(shared.DSN) as db:
        original = db.execute(
            "select original_document_id from public.business_email_deliveries where id = %s",
            (delivery.record_id,),
        ).fetchone()[0]
        # Disconnecting the email's upload fires the tombstone trigger, which
        # blanks the delivery; deleting the attachment's upload cascades.
        db.execute(
            "update public.financial_source_connections set status = 'disconnected',"
            " disconnected_at = now(), secret_ciphertext = null, sync_cursor = null,"
            " attention_code = null, lease_holder = null where id = %s",
            (original,),
        )
        db.execute("set local argus.business_purge = 'on'")
        db.execute(
            "delete from public.business_email_senders where id = %s", (sender.record_id,)
        )
        db.commit()
        assert search_index.drift(db) == 0
    assert _find(web, "factura")["email_deliveries"].total == 0
    assert _find(web, "proveedor@example.test")["email_senders"].total == 0
    assert [hit.record_id for hit in _find(web, "forwarded")["documents"].rows] == [
        attachment.record_id
    ]


def test_bandeja_matches_the_group_total_for_email_sender(
    web,  # noqa: ANN001, F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, route = _email_runtime(web, monkeypatch, _message(1))
    # A rejected delivery with no original is an email row in Bandeja.
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "insert into public.business_email_deliveries "
            "(provider, external_id, recipients, route_id, space_id, principal_id, state, sender, subject, error_code) "
            "values ('resend', %s, '[]', %s, %s, %s, 'rejected', %s, 'Comprobante de prueba', 'email_no_attachment')",
            (
                str(uuid4()),
                route.id,
                web.alice.space_id,
                web.alice.id,
                "proveedor@example.test",
            ),
        )
    query = "proveedor@example.test"
    group = _find(web, query)["email_deliveries"]
    matches = web.client.get(
        f"{API}/business/search/matches",
        params={"q": query, "list": "bandeja"},
        headers=web.alice.headers,
    )
    assert matches.status_code == 200, matches.text
    ids = set(matches.json()["email_deliveries"])
    response = web.client.get(
        f"{API}/business/email/deliveries", headers=web.alice.headers
    )
    assert response.status_code == 200, response.text
    assert {
        delivery["id"] for delivery in response.json()["items"] if delivery["standing"]
    } == ids
    assert len(ids) == group.total == 1


@pytest.mark.parametrize("scope", [None, "bandeja"])
def test_sender_rule_stays_in_search_without_a_bandeja_list_match(
    web,  # noqa: ANN001, F811
    monkeypatch: pytest.MonkeyPatch,
    scope: str | None,
) -> None:
    _email_runtime(web, monkeypatch, _message(1))
    query = "proveedor@example.test"
    params = {"q": query}
    if scope:
        params["scope"] = scope
    answer = web.client.get(
        f"{API}/business/search", params=params, headers=web.alice.headers
    )
    assert answer.status_code == 200, answer.text
    assert [group["kind"] for group in answer.json()["groups"]] == ["email_senders"]
    matches = web.client.get(
        f"{API}/business/search/matches",
        params={"q": query, "list": "bandeja"},
        headers=web.alice.headers,
    )
    assert matches.status_code == 200, matches.text
    assert matches.json() == {"documents": [], "email_deliveries": []}
