"""The reaction a sender sees follows the file (#2562): one table from the
file's state to the emoji, a reaction that only moves forward, and the Cloud
API reaction message on the wire."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import get_args

import httpx
import pytest
from argus.domain.ingestion.secrets import SecretBox, SecretUnreadable
from argus.domain.ingestion.whatsapp.identity import WhatsAppKeys
from argus.domain.ingestion.whatsapp.payload import MediaMessage
from argus.domain.ingestion.whatsapp.reactions import (
    STATES,
    FileState,
    next_reaction,
    saved,
)
from argus.domain.ingestion.whatsapp.replies import (
    CloudApiTransport,
    ReplyFailed,
    reaction_payload,
)
from argus.domain.ingestion.whatsapp.reply_groups import ReplyGroupCodec
from argus.domain.ingestion.whatsapp.store import SenderLink, Settlement
from faker import Faker

fake = Faker()

# The lock of 2026-11-29, one row per state of the file.
LOCKED = {
    "working": "👀",
    "read_limit": "👀",
    "done": "✅",
    "not_saved": None,
}


@pytest.mark.parametrize(("state", "emoji"), LOCKED.items())
def test_each_file_state_shows_its_locked_reaction(state: FileState, emoji: str | None) -> None:
    assert STATES[state].reaction == emoji


def test_the_table_names_every_file_state() -> None:
    assert set(STATES) == set(get_args(FileState)) == set(LOCKED)


def test_only_a_final_state_stops_watching_the_file() -> None:
    assert {state for state, shown in STATES.items() if shown.recheck is None} == {
        "done",
        "not_saved",
    }


@pytest.mark.parametrize(
    ("shown", "state", "sent"),
    [
        (None, "working", "👀"),
        (None, "read_limit", "👀"),
        (None, "done", "✅"),
        (None, "not_saved", None),
        ("👀", "working", None),
        ("👀", "read_limit", None),
        ("👀", "done", "✅"),
        ("✅", "working", None),
        ("✅", "read_limit", None),
        ("✅", "done", None),
    ],
)
def test_a_reaction_moves_forward_once_per_state(shown, state, sent) -> None:  # noqa: ANN001
    assert next_reaction(shown, state) == sent


@pytest.mark.parametrize(
    ("settlement", "is_saved"),
    [
        (Settlement("captured", "owner", "file"), True),
        (Settlement("captured", "owner", "file", duplicate=True), False),
        (Settlement("rejected", "owner", error_code="whatsapp_media_unsupported"), False),
        (Settlement("failed", "owner", error_code="whatsapp_media_expired"), False),
        (Settlement("linked", "owner"), False),
    ],
)
def test_only_a_newly_saved_file_is_saved(settlement: Settlement, is_saved: bool) -> None:
    assert saved(settlement) is is_saved


@pytest.mark.asyncio
@pytest.mark.parametrize("emoji", ["👀", "✅"])
async def test_a_reaction_posts_the_cloud_api_reaction_message(emoji: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.REACTION"}]})

    to, message_id = fake.msisdn(), f"wamid.{fake.uuid4()}"
    transport = CloudApiTransport(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        access_token="test-access-token",
        phone_number_id="100000000000001",
        graph_api_version="v23.0",
    )
    await transport.send(reaction_payload(to=to, message_id=message_id, emoji=emoji))
    [request] = seen
    assert str(request.url) == "https://graph.facebook.com/v23.0/100000000000001/messages"
    assert json.loads(request.content) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "reaction",
        "reaction": {"message_id": message_id, "emoji": emoji},
    }


@pytest.mark.asyncio
async def test_a_refused_send_carries_the_graph_code() -> None:
    transport = CloudApiTransport(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(400, json={"error": {"code": 131009}})
            )
        ),
        access_token="test-access-token",
        phone_number_id="100000000000001",
        graph_api_version="v23.0",
    )
    with pytest.raises(ReplyFailed) as refused:
        await transport.send(
            reaction_payload(to=fake.msisdn(), message_id="wamid.GONE", emoji="✅")
        )
    assert (str(refused.value), refused.value.graph_code) == ("400:131009", "131009")


def test_the_kept_sample_opens_only_for_its_own_message_and_sender() -> None:
    keys = WhatsAppKeys(fake.pystr(min_chars=32, max_chars=40))
    codec = ReplyGroupCodec(SecretBox(fake.binary(length=32)), keys)
    sender, message_id = fake.msisdn(), f"wamid.{fake.uuid4()}"
    now = datetime.now(timezone.utc)
    message = MediaMessage(message_id, sender, now, fake.uuid4(), "image/png", "factura.png")
    link = SenderLink(fake.uuid4(), sender[-4:], now, "es-419", fake.uuid4())
    sample = codec.pending(message, link).sample
    sealed, key = base64.b64decode(sample["sealed"]), keys.message(message_id).hex()

    opened = codec.opened(key, sealed, keys.sender(sender))
    assert (opened["sender"], opened["message_id"]) == (sender, message_id)
    with pytest.raises(SecretUnreadable):
        codec.opened(keys.message("wamid.OTHER").hex(), sealed, keys.sender(sender))
    with pytest.raises(SecretUnreadable):
        codec.opened(key, sealed, keys.sender(fake.msisdn()))
