"""On real Postgres, a held WhatsApp file whose read was refused waits as
``read_failed``, which Archivos sin negocio shows as «No se pudo leer» (#2562).
It never waits as «El documento no trae RNC del comprador» and is never placed by an RNC it
shows. The WhatsApp reply stays as approved."""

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
from faker import Faker

from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.whatsapp_support import ALICE_PHONE, RECEIPT_PNG
from tests.test_whatsapp_intake_postgres import _counts, _worker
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
async def test_a_held_file_with_nothing_to_read_waits_as_read_failed(
    actions, users, monkeypatch, kind  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    extractor.buyer_rnc = None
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
    assert body.splitlines() == [
        "Recibimos 3 facturas, gracias.",
        "📌  3 quedaron sin negocio. Te esperan en Cuadrao.",
    ]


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

    [row] = held_files(world.documents.store).list_for_user(world.alice)
    assert (row.connection_id, row.state, row.reason) == (unread, "held", "read_failed")
    [body] = await _reply(world)
    assert body.splitlines() == [
        "Recibimos tu factura, gracias.",
        "📌  1 quedó sin negocio. Te espera en Cuadrao.",
    ]


@pytest.mark.asyncio
async def test_a_file_the_only_business_cannot_read_waits_with_its_sender(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    screen = _file()
    _reader(extractor, monkeypatch, {screen: "unreadable"}, buyer=extractor.buyer_rnc)

    [connection_id] = await _forward(world, screen)

    [row] = held_files(world.documents.store).list_for_user(world.alice)
    assert (row.connection_id, row.state, row.reason) == (
        connection_id,
        "held",
        "read_failed",
    )
    assert world.captures(world.alice) == [connection_id]
    [body] = await _reply(world)
    assert body.splitlines() == [
        "Recibimos tu factura, gracias.",
        "📌  1 quedó sin negocio. Te espera en Cuadrao.",
    ]


@pytest.mark.asyncio
async def test_business_closes_between_claim_and_send(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    pool = world.documents.business_actions.authority.pool
    await _forward(world, _file())
    space = world.business(world.alice).space_id
    groups = world.store.reply_groups
    world.clock.now += timedelta(minutes=1)
    attempt = groups.claim(now=world.clock.now, limit=10)
    assert len(attempt.outcomes.businesses) == 1
    with pool.connection() as db:
        db.execute("update public.spaces set closed_at=now() where id=%s", (space,))
    assert not groups.authorized(attempt, now=world.clock.now)
    # A different worker claims the refreshed group after a restart.
    restarted = type(groups)(pool)
    fresh = restarted.claim(now=world.clock.now, limit=10)
    assert restarted.authorized(fresh, now=world.clock.now)
    assert fresh.outcomes.held == 0
    assert fresh.outcomes.businesses == (("", 1),)
    # The file was placed, but a now-inaccessible Business name stays private.
    assert "1 negocio más" in world.intake.reply_codec.payload(fresh)["text"]["body"]
    restarted.finish(fresh, now=world.clock.now, outcome="sent")
    assert restarted.claim(now=world.clock.now, limit=10) is None
    assert not _counts(pool, world)
