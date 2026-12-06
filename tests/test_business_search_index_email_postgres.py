"""Over HTTP on the real app, Auth and Postgres: an email, its attachment and
its sender rule are found from the Business search index, and the index still
equals its projection after a trigger blanks the delivery and a row is deleted."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import search_index
from argus.domain.business.search import parse

from tests import test_financial_accounts_postgres as shared
from tests.business.test_business_email_api import WEBHOOK, signed
from tests.test_business_reading_setting_postgres import (  # noqa: F401
    _email_runtime,
    pytestmark,
    web,
)
from tests.test_business_search_email_postgres import _message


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
