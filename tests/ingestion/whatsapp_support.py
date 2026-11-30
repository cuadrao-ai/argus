"""Replay fixtures, signing, a scripted Graph API and a recording reply transport.

Nothing here opens a socket: Graph traffic goes through ``httpx.MockTransport``
and replies are appended to a list.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from argus.domain.ingestion.whatsapp import intake as intake_module
from argus.domain.ingestion.whatsapp.store import Settlement

from tests.document_extractor_support import StubPreparation

FIXTURES = Path(__file__).parents[1] / "fixtures" / "whatsapp"
DOCUMENT_FIXTURES = Path(__file__).parents[1] / "document_extraction_fixtures"
APP_SECRET = "test-app-secret"
VERIFY_TOKEN = "test-verify-token"
SENDER_KEY = "test-sender-key"
PHONE_NUMBER_ID = "100000000000001"
ALICE_PHONE = "15550101234"
BOB_PHONE = "15550105678"
STRANGER_PHONE = "15550109999"
RECEIPT_PNG = (DOCUMENT_FIXTURES / "receipt-dop.png").read_bytes()
RECEIPT_PDF = (DOCUMENT_FIXTURES / "statement-dop.pdf").read_bytes()

ENV = {
    "CUADRAO_WHATSAPP_INTAKE_ENABLED": "true",
    "CUADRAO_WHATSAPP_VERIFY_TOKEN": VERIFY_TOKEN,
    "CUADRAO_WHATSAPP_APP_SECRET": APP_SECRET,
    "CUADRAO_WHATSAPP_ACCESS_TOKEN": "test-access-token",
    "CUADRAO_WHATSAPP_SENDER_KEY": SENDER_KEY,
    "CUADRAO_WHATSAPP_NUMBER_ID": PHONE_NUMBER_ID,
    "CUADRAO_WHATSAPP_DISPLAY_PHONE_NUMBER": "+1 555 000 9999",
    "ARGUS_DOCUMENT_EXTRACTION_ENABLED": "true",
    # A fixed test key: photos are acknowledged only once sealed with it.
    "ARGUS_INGESTION_SECRET_KEY": "dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHQ=",
}


def fixture(name: str, **overrides: Any) -> dict[str, Any]:
    """A fixture body with the first message's fields replaced.

    ``text`` replaces a text body; any other keyword replaces that message key.
    """

    body = json.loads((FIXTURES / name).read_text())
    message = body["entry"][0]["changes"][0]["value"].get("messages", [{}])[0]
    for key, value in overrides.items():
        if key == "text":
            message["text"] = {"body": value}
        elif key == "sender":
            message["from"] = value
        else:
            message[key] = value
    return copy.deepcopy(body)


def encode(body: dict[str, Any], sent_at: datetime | None = None) -> bytes:
    """The raw body, with every message stamped ``sent_at`` (default: now)."""

    stamp = str(int((sent_at or datetime.now(timezone.utc)).timestamp()))
    body = copy.deepcopy(body)
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            for message in change.get("value", {}).get("messages", []):
                message["timestamp"] = stamp
    return json.dumps(body).encode()


def sign(raw: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


@dataclass
class Media:
    content: bytes
    mime_type: str
    meta_status: int = 200
    download_status: int = 200
    host: str = "lookaside.fbsbx.com"
    content_length: str | None = None
    file_size: int | None = None
    url: str | None = None


@dataclass
class FakeGraph:
    """Answers ``GET /{version}/{media-id}`` and the CDN download it points to."""

    media: dict[str, Media] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == "Bearer test-access-token"
        if request.url.host == "graph.facebook.com":
            media_id = request.url.path.rsplit("/", 1)[-1]
            item = self.media.get(media_id)
            if item is None or item.meta_status != 200:
                return httpx.Response(item.meta_status if item else 404)
            return httpx.Response(
                200,
                json={
                    "messaging_product": "whatsapp",
                    "url": item.url
                    or f"https://{item.host}/whatsapp_business/attachments/?mid={media_id}",
                    "mime_type": item.mime_type,
                    "sha256": hashlib.sha256(item.content).hexdigest(),
                    "file_size": item.file_size
                    if item.file_size is not None
                    else len(item.content),
                    "id": media_id,
                },
            )
        media_id = request.url.params["mid"]
        item = self.media[media_id]
        headers = (
            {"content-length": item.content_length}
            if item.content_length is not None
            else {}
        )
        if item.download_status != 200:
            return httpx.Response(item.download_status)
        return httpx.Response(200, content=item.content, headers=headers)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def hosts(self) -> set[str]:
        return {request.url.host for request in self.requests}


@dataclass
class RecordingTransport:
    sent: list[dict[str, Any]] = field(default_factory=list)

    async def send(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)

    def bodies(self) -> list[str]:
        return [
            payload["text"]["body"] for payload in self.sent if payload.get("type") == "text"
        ]

    def read_ids(self) -> list[str]:
        return [
            payload["message_id"] for payload in self.sent if payload.get("status") == "read"
        ]

    def reactions(self) -> list[tuple[str, str]]:
        return [
            (payload["reaction"]["message_id"], payload["reaction"]["emoji"])
            for payload in self.sent
            if payload.get("type") == "reaction"
        ]


class RefusingExtractor(StubPreparation):
    """Fails the test if anything tries to prepare a WhatsApp capture."""

    calls = 0

    async def extract(self, **_: Any):  # noqa: ANN201
        RefusingExtractor.calls += 1
        raise AssertionError("WhatsApp intake must never start AI preparation")


class ExpiringBudget:
    """Stands in for ``intake._bounded``. Processing in flight when ``started``
    is set runs out of budget at that moment, however long its setup took;
    processing that begins after it keeps its full budget."""

    def __init__(self, started: asyncio.Event) -> None:
        self.started, self.expired = started, asyncio.Event()
        self.bounded = intake_module._bounded

    async def __call__(self, task: asyncio.Task, timeout: float) -> Settlement:
        if self.started.is_set():
            return await self.bounded(task, timeout)
        entered = asyncio.create_task(self.started.wait())
        try:
            await asyncio.wait(
                {task, entered}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            entered.cancel()
            await asyncio.gather(entered, return_exceptions=True)
        if task.done():
            return task.result()
        self.expired.set()
        return await self.bounded(task, timeout=0)
