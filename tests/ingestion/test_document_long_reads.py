"""A long document's read (#2660). Each finish reason other than "stop" means
one thing. "length" is an answer cut off at the output cap: the read ends on
its own code, is never read again and keeps what the DGII QR stated. "error" is
the provider failing while it answered: the read is taken again like a timeout.
Any other reason is an answer that came back wrong. Every take that fails
after a provider call logs how its answer ended and what it cost with the
document's id. Nothing here reaches a provider: the real call runs over a
scripted HTTP transport."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import httpx
import pytest
from argus.domain.business.read_budget import ReadBudgetSettings
from argus.domain.ingestion.documents.breaker import BreakerState
from argus.domain.ingestion.documents.config import (
    BREAKER_FAILURES,
    MAX_PROVIDER_CALLS,
    PROVIDER_CALLS_PER_READ,
    call_seconds,
)
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.failures import (
    ANSWER_CUT_OFF,
    classify,
    provider_answered,
    provider_failure_code,
    read_once_more,
    repeats,
)
from argus.domain.ingestion.documents.preparation import PreparedDocument
from argus.domain.ingestion.documents.service import DocumentServiceError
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
# Finish reasons that are an answer that came back wrong: a filter, and a
# reason the reader does not know.
WRONG = ["content_filter", "tool_calls"]


def _page() -> bytes:
    page = io.BytesIO()
    Image.new("RGB", (40, 40), fake.hex_color()).save(page, format="JPEG")
    return page.getvalue()


class Answer:
    """One provider answer with made-up usage. ``reasoning_tokens`` None is
    a provider that reports no reasoning count."""

    def __init__(self, finish_reason: str | None) -> None:
        self.finish_reason = finish_reason
        self.prompt_tokens = fake.random_int(5000, 9000)
        self.completion_tokens = fake.random_int(200, 16000)
        self.reasoning_tokens: int | None = fake.random_int(0, 4000)
        self.cost = fake.random_int(1000, 90000) / 1_000_000
        whole = json.dumps(observation("250.50"))
        self.content = whole if finish_reason == "stop" else whole[: len(whole) // 2]

    def body(self) -> dict[str, object]:
        usage: dict[str, object] = {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost": self.cost,
        }
        if self.reasoning_tokens is not None:
            usage["completion_tokens_details"] = {
                "reasoning_tokens": self.reasoning_tokens
            }
        return {
            "choices": [
                {
                    "finish_reason": self.finish_reason,
                    "message": {"content": self.content},
                }
            ],
            "usage": usage,
        }


@pytest.fixture
def wire(rig, monkeypatch):
    """The provider's HTTP side: ``wire(answer)`` scripts the next request's
    answer, an ``Answer``, an HTTP status or an error the transport raises;
    ``wire.sent`` counts the requests that reached it. The page the reader
    sees is one small image, with ``wire.qr`` as its decoded DGII QR."""
    script: list[Answer | int | Exception] = []

    def answers(*scripted: Answer | int | Exception) -> None:
        script.extend(scripted)

    answers.sent = 0
    answers.qr = None

    async def respond(_: httpx.Request) -> httpx.Response:
        answers.sent += 1
        answer = script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer.body())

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


def _failed_takes(events: list[dict]) -> list[dict]:
    """The line of each take that failed, in order: every take the queue
    repeats, then the one that ended the read."""
    waits = _named(events, "document_take_failed")
    return [*waits, *_named(events, "document_read_failed")]


@pytest.mark.asyncio
async def test_an_answer_at_the_output_cap_ends_the_read_on_its_own_code_and_is_never_read_again(
    rig, wire
):
    wire(Answer("length"), Answer("stop"))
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


async def _ask_for_the_read(rig, connection: str) -> None:
    """What every channel's ask comes to: the owner's "Leer de nuevo", a
    resend, the read budget's resume."""
    rig.service.queue(
        user_id=rig.owner, connection_id=connection, consent=True, scope=rig.scope
    )


async def _read_it(rig, connection: str) -> None:
    await rig.service.resume(
        user_id=rig.owner, connection_id=connection, scope=rig.scope
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("ask", [_ask_for_the_read, _read_it])
async def test_a_cut_off_read_refuses_every_ask_to_read_the_file_again(rig, wire, ask):
    wire(Answer("length"), Answer("stop"))
    connection = await rig.queued()
    assert await rig.take() == ANSWER_CUT_OFF
    cut_off = rig.draft(connection)

    with pytest.raises(DocumentServiceError) as refused:
        await ask(rig, connection)

    assert (refused.value.code, refused.value.retryable) == (ANSWER_CUT_OFF, False)
    assert rig.draft(connection) == cut_off, "the draft keeps why its read ended"
    rig.jobs.start(user_id=rig.owner, connection_id=connection)
    assert rig.pull() is None
    assert (wire.sent, rig.budget.charged) == (1, 1)


@pytest.mark.asyncio
async def test_the_sweep_leaves_a_cut_off_read_alone_whatever_its_attempt_says(
    rig, wire
):
    wire(Answer("length"), Answer("stop"))
    connection = await rig.queued()
    assert await rig.take() == ANSWER_CUT_OFF
    cut_off, job = rig.draft(connection), rig.job(connection)
    assert rig.store.advance(
        user_id=rig.owner,
        connection_id=connection,
        now=rig.clock(),
        expected_attempt_id=job.attempt_id,
        job=job.model_copy(update={"retry": True}),
    )

    report = rig.jobs.sweep()

    assert (report.redispatched, report.rerun, report.errors) == ([], [], 0)
    assert rig.draft(connection) == cut_off
    assert rig.pull() is None
    assert wire.sent == 1


@pytest.mark.parametrize(
    "finish_reason, code, kind, once_more",
    [
        ("length", ANSWER_CUT_OFF, "permanent", False),
        ("error", retries.FAILED, "transient", True),
        *((reason, retries.FAILED, "permanent", False) for reason in WRONG),
    ],
)
def test_each_finish_reason_means_one_thing(finish_reason, code, kind, once_more):
    ended = IncompleteAnswer(finish_reason)
    assert provider_failure_code(ended) == code
    assert classify(ended).kind == kind
    assert read_once_more(ended) is once_more
    assert provider_answered(ended) is (kind != "transient"), (
        "only a provider that failed counts toward opening the breaker"
    )
    assert repeats(code) is (finish_reason == "length"), (
        "only the output cap cuts the same file off every time"
    )


@pytest.mark.asyncio
async def test_an_answer_the_provider_broke_off_is_read_once_more_like_a_timeout(
    rig, wire, events
):
    wire(Answer("error"), Answer("stop"))
    connection = await rig.queued()

    assert await rig.take() == "prepared"

    assert rig.draft(connection).status == "review_ready"
    assert (wire.sent, rig.budget.charged, rig.saves) == (2, 2, 1)
    assert rig.job(connection).provider_calls == PROVIDER_CALLS_PER_READ
    [again] = [record for record in events if "reading once more" in record["message"]]
    assert connection in again["message"] and "finish_reason=error" in again["message"]
    assert _named(events, "document_read_failed") == []


@pytest.mark.asyncio
async def test_an_answer_broken_off_every_time_ends_where_a_failure_for_now_ends(
    rig, wire, events
):
    broken = [Answer("error") for _ in range(MAX_PROVIDER_CALLS)]
    wire(*broken, Answer("stop"))
    wire.qr = parse_dgii_url(timbre_url(fake, issued=date(2026, 11, 28)))
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED
    assert rig.leyendo(connection), "the person never sees a failure for now"
    assert rig.job(connection).provider_calls == wire.sent == PROVIDER_CALLS_PER_READ
    assert len(rig.breaker.state.failures) == PROVIDER_CALLS_PER_READ
    failed_calls = [
        record
        for record in events
        if record["message"].startswith("Document extraction provider failed")
    ]
    assert len(failed_calls) == 1 and "finish_reason=error" in failed_calls[0]["message"]
    while rig.draft(connection).status == "queued":
        rig.wait_out(connection)
        # Past the breaker's window, so this is the retries alone.
        rig.clock.pass_(call_seconds())
        assert await rig.take() == retries.FAILED

    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("needs_attention", retries.FAILED)
    assert draft.source_available, "the person can still ask to read it again"
    assert rig.store.get(user_id=rig.owner, connection_id=connection) is None
    assert wire.sent == rig.budget.charged == MAX_PROVIDER_CALLS
    assert len(_named(events, "document_read_failed")) == 1, "the read ends once"
    takes = [record["extra"] for record in _failed_takes(events)]
    assert [
        (take["connection_id"], take["code"], take["kind"], take["finish_reason"])
        for take in takes
    ] == [(connection, retries.FAILED, "transient", "error")] * 2
    # Each take logs what its own calls cost, so the lines add up to the read.
    assert [take["cost_usd"] for take in takes] == [
        broken[0].cost + broken[1].cost,
        broken[2].cost + broken[3].cost,
    ]
    assert takes[0]["retry_in_s"] > 0, "the first take waits in the queue"
    assert takes[1]["retry_in_s"] is None, "the last take ended the read"
    rig.clock.pass_(24 * 3600)
    assert rig.pull() is None and wire.sent == MAX_PROVIDER_CALLS


@pytest.mark.asyncio
@pytest.mark.parametrize("finish_reason", WRONG)
async def test_any_other_finish_reason_is_a_wrong_answer_not_a_cut_off(
    rig, wire, events, finish_reason
):
    wrong = Answer(finish_reason)
    wire(wrong, Answer("stop"))
    wire.qr = parse_dgii_url(timbre_url(fake, issued=date(2026, 11, 28)))
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED

    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("needs_attention", retries.FAILED)
    assert rig.store.get(user_id=rig.owner, connection_id=connection) is None, (
        "only a cut-off read keeps its QR as a draft"
    )
    assert (wire.sent, rig.budget.charged, rig.saves) == (1, 1, 0)
    assert rig.breaker.state.failures == (), "the provider answered"
    [failed] = _named(events, "document_read_failed")
    logged = failed["extra"]
    assert (
        logged["connection_id"],
        logged["code"],
        logged["kind"],
        logged["finish_reason"],
        logged["cost_usd"],
    ) == (connection, retries.FAILED, "permanent", finish_reason, wrong.cost)
    rig.clock.pass_(24 * 3600)
    assert rig.pull() is None, "the queue takes a wrong answer once"

    # The person's own "Leer de nuevo" is still theirs, as before (#2660).
    rig.service.queue(
        user_id=rig.owner, connection_id=connection, consent=True, scope=rig.scope
    )
    rig.jobs.start(user_id=rig.owner, connection_id=connection)
    assert await rig.take() == "prepared"
    assert wire.sent == 2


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


FIELDS = {
    "connection_id",
    "code",
    "kind",
    "finish_reason",
    "prompt_tokens",
    "completion_tokens",
    "reasoning_tokens",
    "cost_usd",
    "duration_ms",
    "retry_in_s",
}
# One take that fails after a provider call: what the provider does on each
# call, the code and kind the take ends on, and whether the queue takes the
# read again. A timeout and a broken-off answer are called once more at once.
FAILED_TAKES = [
    pytest.param(
        lambda: [httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")],
        (retries.FAILED, "transient", True),
        id="timeout, then a timeout",
    ),
    pytest.param(
        lambda: [httpx.ReadTimeout("slow"), Answer("error")],
        (retries.FAILED, "transient", True),
        id="timeout, then a broken-off answer",
    ),
    pytest.param(
        lambda: [503], (retries.FAILED, "transient", True), id="503"
    ),
    pytest.param(
        lambda: [httpx.ConnectError("refused")],
        (retries.FAILED, "transient", True),
        id="refused connection",
    ),
    pytest.param(
        lambda: [Answer("length")], (ANSWER_CUT_OFF, "permanent", False), id="cut-off"
    ),
    pytest.param(
        lambda: [Answer("error"), Answer("length")],
        (ANSWER_CUT_OFF, "permanent", False),
        id="broken-off answer, then a cut-off",
    ),
    pytest.param(
        lambda: [Answer("content_filter")],
        (retries.FAILED, "permanent", False),
        id="wrong answer",
    ),
    pytest.param(
        lambda: [400, 400],
        (retries.FAILED, "permanent", False),
        id="400, then 400 on the resend without reasoning",
    ),
]


def _spent(calls: list[object], field: str) -> float | int | None:
    """What the calls that came back with usage reported, added up."""
    known = [
        getattr(call, field)
        for call in calls
        if isinstance(call, Answer) and getattr(call, field) is not None
    ]
    return sum(known) if known else None


def _assert_logs_its_calls(logged: dict, connection: str, calls: list[object]) -> None:
    assert FIELDS <= set(logged), "every field is logged, known or not"
    assert logged["connection_id"] == connection
    last = calls[-1]
    assert logged["finish_reason"] == (
        last.finish_reason if isinstance(last, Answer) else None
    )
    assert logged["prompt_tokens"] == _spent(calls, "prompt_tokens")
    assert logged["completion_tokens"] == _spent(calls, "completion_tokens")
    assert logged["reasoning_tokens"] == _spent(calls, "reasoning_tokens")
    assert logged["cost_usd"] == _spent(calls, "cost")
    assert isinstance(logged["duration_ms"], int) and logged["duration_ms"] >= 0


@pytest.mark.asyncio
@pytest.mark.parametrize("calls, ends", FAILED_TAKES)
async def test_every_take_that_fails_after_a_provider_call_logs_what_it_cost(
    rig, wire, events, calls, ends
):
    """The first take and each take the queue picks up later log the same
    line, whether the take ends the read or the read waits for another."""
    code, kind, again = ends
    scripts = [calls()]
    wire(*scripts[0])
    connection = await rig.queued()

    assert await rig.take() == code
    while rig.draft(connection).status == "queued":
        assert rig.leyendo(connection)
        scripts.append(calls())
        wire(*scripts[-1])
        rig.wait_out(connection)
        # Past the breaker's window, so the breaker holds no take back.
        rig.clock.pass_(call_seconds())
        assert await rig.take() == code

    takes = _failed_takes(events)
    assert len(_named(events, "document_read_failed")) == 1, "the read ends once"
    assert len(takes) == len(scripts), "one line for each take"
    assert (len(takes) > 1) == again
    for take, its_calls in zip(takes, scripts, strict=True):
        logged = take["extra"]
        assert (logged["code"], logged["kind"]) == (code, kind)
        _assert_logs_its_calls(logged, connection, its_calls)
        for name in FIELDS:
            assert f"{name}={logged[name]}" in take["message"]
    waits = [take["extra"]["retry_in_s"] for take in takes]
    assert all(wait > 0 for wait in waits[:-1]), "a take the queue repeats says when"
    assert waits[-1] is None, "the last take ended the read"
    assert wire.sent == sum(len(script) for script in scripts)


@pytest.mark.asyncio
async def test_a_take_the_queue_picked_up_later_logs_its_own_calls_when_it_reads(
    rig, wire, events
):
    broken, whole = [Answer("error"), Answer("error")], Answer("stop")
    wire(*broken, whole)
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED
    rig.wait_out(connection)
    assert await rig.take() == "prepared"

    assert _named(events, "document_read_failed") == [], "the read never failed"
    [failed] = _named(events, "document_take_failed")
    _assert_logs_its_calls(failed["extra"], connection, broken)
    [succeeded] = _named(events, "document_read_succeeded")
    assert succeeded["extra"]["cost_usd"] == whole.cost


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", ["budget", "breaker"])
async def test_a_take_whose_second_call_is_refused_still_logs_the_first_call(
    rig, wire, events, refusal
):
    """The first call was made and charged. Whatever stops the take before its
    second call, the first call's cost is logged with the document."""
    broken = Answer("error")
    wire(broken, Answer("stop"))
    if refusal == "budget":
        rig.budget.settings = ReadBudgetSettings(per_day=1)
    else:
        rig.breaker.state = BreakerState(
            failures=(rig.clock(),) * (BREAKER_FAILURES - 1)
        )
    connection = await rig.queued()

    code = await rig.take()

    assert wire.sent == 1 and code != retries.FAILED
    [failed] = _failed_takes(events)
    assert failed["extra"]["code"] == code
    assert (failed["extra"]["retry_in_s"] is not None) == (refusal == "breaker")
    _assert_logs_its_calls(failed["extra"], connection, [broken])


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
@pytest.mark.parametrize(
    "reported",
    [None, 0, fake.random_int(1, 4000)],
    ids=["not reported", "zero", "counted"],
)
async def test_a_read_logs_the_reasoning_tokens_its_provider_reported(
    rig, wire, events, reported
):
    """The count comes from the call's usage: 0 stays 0, and a provider that
    reports no count logs none."""
    whole = Answer("stop")
    whole.reasoning_tokens = reported
    wire(whole)
    connection = await rig.queued()

    assert await rig.take() == "prepared"

    [succeeded] = _named(events, "document_read_succeeded")
    assert succeeded["extra"]["connection_id"] == connection
    assert succeeded["extra"]["reasoning_tokens"] == reported
    assert f"reasoning_tokens={reported}" in succeeded["message"]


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
