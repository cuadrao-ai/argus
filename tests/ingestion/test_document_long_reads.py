"""A long document's read (#2660). An answer the provider cut off before it was
whole ends the read on its own code, is never read again, logs what it cost
with the document's id, and keeps what the DGII QR stated. Nothing here reaches
a provider: the real call runs over a scripted HTTP transport."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import httpx
import pytest
from argus.domain.ingestion.documents.config import call_seconds
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.failures import (
    ANSWER_CUT_OFF,
    classify,
    provider_answered,
    repeats,
)
from argus.domain.ingestion.documents.preparation import PreparedDocument
from argus.llm import openrouter
from argus.llm.openrouter_transport import IncompleteAnswer
from faker import Faker
from loguru import logger
from PIL import Image

from tests.dgii_qr_support import timbre_url
from tests.ingestion import test_document_read_retries as retries
from tests.ingestion.test_document_jobs_api import observation

fake = Faker("es_MX")
rig = retries.rig
# Finish reasons other than "stop": the output cap, a filter, an upstream error.
CUT_OFF = ["length", "content_filter", "error"]


def _page() -> bytes:
    page = io.BytesIO()
    Image.new("RGB", (40, 40), fake.hex_color()).save(page, format="JPEG")
    return page.getvalue()


class Answer:
    """One provider answer with made-up usage."""

    def __init__(self, finish_reason: str | None) -> None:
        self.finish_reason = finish_reason
        self.prompt_tokens = fake.random_int(5000, 9000)
        self.completion_tokens = fake.random_int(200, 16000)
        self.cost = fake.random_int(1000, 90000) / 1_000_000
        whole = json.dumps(observation("250.50"))
        self.content = whole if finish_reason == "stop" else whole[: len(whole) // 2]

    def body(self) -> dict[str, object]:
        return {
            "choices": [
                {
                    "finish_reason": self.finish_reason,
                    "message": {"content": self.content},
                }
            ],
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "cost": self.cost,
            },
        }


@pytest.fixture
def wire(rig, monkeypatch):
    """The provider's HTTP side: ``wire(answer)`` scripts the next request's
    answer; ``wire.sent`` counts the requests that reached it. The page the
    reader sees is one small image, with ``wire.qr`` as its decoded DGII QR."""
    script: list[Answer] = []

    def answers(*scripted: Answer) -> None:
        script.extend(scripted)

    answers.sent = 0
    answers.qr = None

    async def respond(_: httpx.Request) -> httpx.Response:
        answers.sent += 1
        return httpx.Response(200, json=script.pop(0).body())

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        openrouter.httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(
        rig.service.extractor,
        "prepare",
        lambda *_, **__: PreparedDocument(1, (_page(),), dgii_qr=answers.qr),
    )
    return answers


@pytest.fixture
def events():
    """Every log record written while the test runs, with its fields."""
    seen: list[dict] = []
    sink = logger.add(lambda message: seen.append(message.record), level="INFO")
    yield seen
    logger.remove(sink)


def _named(events: list[dict], name: str) -> list[dict]:
    return [record for record in events if record["message"].startswith(name + " ")]


@pytest.mark.asyncio
@pytest.mark.parametrize("finish_reason", CUT_OFF)
async def test_a_cut_off_answer_ends_the_read_on_its_own_code_and_is_never_read_again(
    rig, wire, finish_reason
):
    wire(Answer(finish_reason), Answer("stop"))
    connection = await rig.queued()

    assert await rig.take() == ANSWER_CUT_OFF

    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("needs_attention", ANSWER_CUT_OFF)
    assert not rig.leyendo(connection)
    assert (wire.sent, rig.budget.charged, rig.saves) == (1, 1, 0)
    rig.clock.pass_(24 * 3600)
    assert rig.pull() is None, "the queue never takes a cut-off read again"
    report = rig.jobs.sweep()
    assert (report.redispatched, report.rerun) == ([], [])
    assert wire.sent == 1


@pytest.mark.parametrize("finish_reason", CUT_OFF)
def test_a_cut_off_is_an_answer_that_repeats_so_its_failure_class_never_retries_it(
    finish_reason,
):
    cut_off = IncompleteAnswer(finish_reason)
    assert classify(cut_off).kind == "permanent"
    assert provider_answered(cut_off), "the provider is up: the breaker stays closed"
    assert repeats(ANSWER_CUT_OFF)
    assert not repeats("extraction_provider_failed")


@pytest.mark.asyncio
async def test_a_response_with_no_finish_reason_is_a_broken_answer_not_a_cut_off(
    rig, wire
):
    wire(Answer(None))
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED

    assert rig.draft(connection).error_code == retries.FAILED


@pytest.mark.asyncio
async def test_the_lease_a_provider_call_renews_outlasts_a_longer_timeout(
    rig, monkeypatch
):
    monkeypatch.setenv("CUADRAO_OPENROUTER_DOCUMENT_EXTRACTION_TIMEOUT_SECONDS", "400")
    provider = rig.answers(retries.OK, held=True)
    connection = await rig.queued()
    reading = asyncio.create_task(rig.take())
    await asyncio.wait_for(provider.out.wait(), timeout=5)

    lease = rig.service.hub.connections.get_any_scope(
        user_id=rig.owner, connection_id=connection
    ).lease_until
    assert (lease - rig.clock()).total_seconds() >= call_seconds() > 400

    provider.release.set()
    assert await reading == "prepared"


@pytest.mark.asyncio
async def test_a_failed_read_logs_how_it_ended_and_what_it_cost_with_its_document(
    rig, wire, events
):
    cut_off = Answer("length")
    wire(cut_off)
    connection = await rig.queued()

    assert await rig.take() == ANSWER_CUT_OFF

    [failed] = _named(events, "document_read_failed")
    assert connection in failed["message"] and "finish_reason=length" in failed["message"]
    logged = failed["extra"]
    assert (
        logged["connection_id"],
        logged["code"],
        logged["kind"],
        logged["finish_reason"],
        logged["prompt_tokens"],
        logged["completion_tokens"],
        logged["cost_usd"],
    ) == (
        connection,
        ANSWER_CUT_OFF,
        "permanent",
        "length",
        cut_off.prompt_tokens,
        cut_off.completion_tokens,
        cut_off.cost,
    )
    assert isinstance(logged["duration_ms"], int) and logged["duration_ms"] >= 0
    assert _named(events, "document_read_succeeded") == []


@pytest.mark.asyncio
async def test_a_read_that_succeeds_logs_how_its_answer_ended_and_what_it_cost(
    rig, wire, events
):
    whole = Answer("stop")
    wire(whole)
    connection = await rig.queued()

    assert await rig.take() == "prepared"

    [succeeded] = _named(events, "document_read_succeeded")
    assert connection in succeeded["message"]
    assert "finish_reason=stop" in succeeded["message"]
    logged = succeeded["extra"]
    assert (
        logged["connection_id"],
        logged["finish_reason"],
        logged["prompt_tokens"],
        logged["completion_tokens"],
        logged["cost_usd"],
    ) == (
        connection,
        "stop",
        whole.prompt_tokens,
        whole.completion_tokens,
        whole.cost,
    )
    assert isinstance(logged["duration_ms"], int) and logged["duration_ms"] >= 0
    assert _named(events, "document_read_failed") == []


@pytest.mark.asyncio
async def test_a_cut_off_read_keeps_what_its_dgii_qr_stated(rig, wire, events):
    wire.qr = parse_dgii_url(timbre_url(fake, issued=date(2026, 11, 28)))
    wire(Answer("length"))
    connection = await rig.queued()

    assert await rig.take() == "prepared"

    kept = rig.store.get(user_id=rig.owner, connection_id=connection)
    assert kept.dgii_qr == wire.qr
    assert kept.receipt.total == wire.qr.monto_total
    assert kept.issues[0].code == ANSWER_CUT_OFF, "the read still says why it is short"
    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("needs_attention", ANSWER_CUT_OFF)
    assert (wire.sent, rig.budget.charged, rig.saves) == (1, 1, 1)
    [failed] = _named(events, "document_read_failed")
    assert failed["extra"]["connection_id"] == connection
    assert _named(events, "document_read_succeeded") == []


@pytest.mark.asyncio
async def test_a_read_that_failed_for_now_keeps_no_qr_draft_and_is_read_again(
    rig, wire
):
    """Another read follows a failure that may pass, and it decodes the QR
    again: only a read nobody reads again keeps the QR's fields as its draft."""
    wire.qr = parse_dgii_url(timbre_url(fake, issued=date(2026, 11, 28)))
    rig.answers(httpx.ConnectError("refused"), retries.OK)
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED

    assert rig.store.get(user_id=rig.owner, connection_id=connection) is None
    assert rig.leyendo(connection)
    rig.wait_out(connection)
    assert await rig.take() == "prepared"
