"""A landing whose rebuilt copy is missing: only a disposable local database
may run these."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from argus.domain.ingestion.whatsapp import landing
from argus.domain.owner_scope import PERSONAL, BusinessSpace

from tests import test_whatsapp_adopt_postgres as adopt
from tests.ingestion.whatsapp_support import RECEIPT_PNG

actions, users, pool = adopt.actions, adopt.users, adopt.held.pool
desk, sender = adopt.desk, adopt.sender
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark


@pytest.fixture
def held_photo(sender):
    key = uuid4().bytes * 2
    asyncio.run(
        sender.service.upload(
            user_id=sender.owner,
            content=RECEIPT_PNG,
            media_type="image/png",
            filename="photo.png",
            consent=True,
            scope=PERSONAL,
            on_capture=sender.files.capture(
                user_id=sender.owner,
                sender_link_id=sender.sender_link_id,
                provider_message_key=key,
                reason="no_match",
                now=sender.now,
            ),
        )
    )
    [row] = sender.files.list_for_user(sender.owner)
    adopt.inbound(sender, row)
    return row


def lose(sender, kind: str) -> None:
    objects = sender.service.store.objects
    [path] = [path for path in objects.objects if path.startswith(f"{kind}/")]
    objects.remove(path)


def assign_and_land(sender, row) -> dict[str, str]:
    result = sender.service.adopt(
        user_id=sender.owner, held_id=row.id, business_id=sender.space
    )
    assert landing.land(sender.service, sender.owner, result.connection_id)
    return dict(user_id=sender.custodian, connection_id=result.connection_id)


def test_a_photo_assigned_while_its_copy_is_written_is_still_read(sender, held_photo):
    shown = sender.service.source_bytes(
        user_id=sender.owner, connection_id=held_photo.connection_id, scope=PERSONAL
    )
    lose(sender, "rebuilt")
    target = assign_and_land(sender, held_photo)
    store = sender.service.store
    landed = store.draft(**target)
    assert (landed.status, landed.error_code, landed.source_available) == (
        "queued",
        None,
        True,
    )
    assert store.job(**target) is not None
    assert store.source(**target) == RECEIPT_PNG
    assert store.rebuilt(**target) is None
    scope = BusinessSpace(sender.space)
    assert sender.service.source_bytes(**target, scope=scope) == shown
    assert store.rebuilt(**target) == ("image/jpeg", shown)


def test_a_missing_copy_may_be_built_again_by_a_newer_version(sender):
    row = adopt.capture(sender)
    store = sender.service.store
    assert store.save_rebuilt(
        user_id=sender.owner,
        connection_id=row.connection_id,
        content=b"synthetic rebuilt",
        media_type="image/jpeg",
    )
    assert adopt.held.read(sender, row) == "prepared"
    lose(sender, "rebuilt")
    target = assign_and_land(sender, row)
    assert store.draft(**target).status == "review_ready"
    assert store.save_rebuilt(
        **target, content=b"rebuilt by a newer version", media_type="image/jpeg"
    )
    assert store.rebuilt(**target) == ("image/jpeg", b"rebuilt by a newer version")


def test_a_photo_whose_original_is_gone_still_lands_as_unavailable(sender, held_photo):
    lose(sender, "sealed")
    landed = sender.service.store.draft(**assign_and_land(sender, held_photo))
    assert (landed.status, landed.error_code, landed.source_available) == (
        "needs_attention",
        "document_source_unavailable",
        False,
    )
