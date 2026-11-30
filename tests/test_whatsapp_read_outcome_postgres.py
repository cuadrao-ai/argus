"""On real Postgres, a WhatsApp file whose read found nothing to read is held and
counted as a file we could not read (#2562). It never waits as «Sin RNC del
comprador» and the reply never counts it as an invoice."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any

import pytest
from argus.domain.ingestion.documents.extractor import batch_from_result
from argus.domain.ingestion.documents.models import (
    DocumentExtractionError,
    ExtractionResult,
)
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.ingestion.whatsapp.replies import compose_reply
from faker import Faker

from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.whatsapp_support import ALICE_PHONE, RECEIPT_PNG
from tests.test_whatsapp_intake_postgres import _worker
from tests.test_whatsapp_reactions_postgres import _second_business, _send
from tests.test_whatsapp_receipt_read_postgres import (
    _rig,
    _route,
    actions,
    pytestmark,
    users,
)

__all__ = ["_route", "actions", "pytestmark", "users"]

fake = Faker()


@pytest.fixture
def reads_finish_inside_the_request() -> None:
    """Each test takes the queued attempt after capture."""


def _not_a_receipt(kind: str, buyer: str | None, **kwargs: Any):  # noqa: ANN202
    """What the reader returns for a photo of a till screen."""
    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=kind != "unreadable",
            pages_read=[1],
            observations=[],
            receipt=dict(buyer_rnc=buyer) if buyer else None,
        )
    )
    digest = sha256(kwargs["content"]).hexdigest()
    batch = batch_from_result(
        result, digest, kwargs["connection_id"], datetime.now(timezone.utc), 1
    )
    return batch.model_copy(update={"metadata": {"sha256": digest}})


def _reader(  # noqa: ANN001
    extractor, monkeypatch, unread: dict[bytes, str], buyer: str | None = None
) -> None:
    """Read each file in ``unread`` as its kind; any other file as an invoice."""
    invoice = extractor.extract

    async def extract(**kwargs: Any):  # noqa: ANN202
        kind = unread.get(kwargs["content"])
        if kind is None:
            return await invoice(**kwargs)
        await start_request(kwargs)
        extractor.calls += 1
        if kind == "raises":
            raise DocumentExtractionError("encrypted_document")
        return _not_a_receipt(kind, buyer, **kwargs)

    monkeypatch.setattr(extractor, "extract", extract)


async def _forward(world: cases.World, *contents: bytes) -> list[str]:
    """Link, send each file in one forward, then read each one."""
    await world.link(world.alice, ALICE_PHONE)
    world.transport.sent.clear()
    connections = []
    for content in contents:
        message_id = f"wamid.{fake.uuid4()}"
        await _send(world, message_id, content=content)
        connections.append(world.record(message_id).connection_id)
    for connection_id in connections:
        await read_receipt(world.documents, world.alice, connection_id)
    return connections


async def _reply(world: cases.World) -> list[str]:
    world.clock.now += timedelta(minutes=2)
    assert await _worker(world).run_once()
    return world.transport.bodies()


def _reasons(world: cases.World) -> dict[str, str]:
    return {
        row.connection_id: row.reason
        for row in held_files(world.documents.store).list_for_user(world.alice)
    }


def _file() -> bytes:
    return RECEIPT_PNG + fake.binary(length=16)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["unreadable", "no_receipt", "raises"])
async def test_a_held_file_with_nothing_to_read_waits_as_read_failed_not_as_an_invoice(
    actions, users, monkeypatch, kind  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    screen = _file()
    _reader(extractor, monkeypatch, {screen: kind})

    first, second, unread = await _forward(world, _file(), _file(), screen)

    assert _reasons(world) == {
        first: "no_buyer_rnc",
        second: "no_buyer_rnc",
        unread: "read_failed",
    }
    assert extractor.calls == 3
    [body] = await _reply(world)
    received, held, *rest = body.splitlines()
    assert (received, held) == (
        "Recibimos 2 facturas, gracias.",
        "2 quedaron sin negocio. Te esperan en Cuadrao.",
    )
    assert rest == [compose_reply("batch_cant_read_one", language="es-419", n=1)]


@pytest.mark.asyncio
async def test_a_read_with_nothing_to_read_is_not_placed_by_the_rnc_it_names(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    with world.documents.business_actions.authority.pool.connection() as db:
        [buyer] = db.execute(
            "select business_rnc from public.spaces where id=%s",
            (str(actions[1].actor.space_id),),
        ).fetchone()
    screen = _file()
    _reader(extractor, monkeypatch, {screen: "unreadable"}, buyer=buyer)

    [unread] = await _forward(world, screen)

    assert _reasons(world) == {unread: "read_failed"}
    [body] = await _reply(world)
    assert body == compose_reply("batch_cant_read_one", language="es-419", n=1)


@pytest.mark.asyncio
async def test_the_only_business_keeps_a_file_it_cannot_read_without_calling_it_an_invoice(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    screen = _file()
    _reader(extractor, monkeypatch, {screen: "unreadable"})

    [connection_id] = await _forward(world, screen)

    assert held_files(world.documents.store).list_for_user(world.alice) == []
    draft = world.documents.store.draft(user_id=world.alice, connection_id=connection_id)
    assert (draft.status, draft.error_code) == ("needs_attention", "unreadable_document")
    with world.documents.business_actions.authority.pool.connection() as db:
        assert db.execute(
            "select owner_space_id is not null from public.financial_source_connections"
            " where id=%s",
            (connection_id,),
        ).fetchone() == (True,)
    [body] = await _reply(world)
    assert "Recibimos" not in body and "Bandeja" not in body
    assert body == compose_reply("batch_cant_read_one", language="es-419", n=1)
