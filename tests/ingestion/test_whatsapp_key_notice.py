"""The operator hears about the WhatsApp key before it ends, once per notice,
and the key itself never leaves the request to Meta."""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from email import message_from_string
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import httpx
import pytest
from argus.api import whatsapp_key_notice
from argus.api.main import app
from argus.domain import resend_email
from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings
from argus.domain.ingestion.whatsapp.key_notice import check_key
from fastapi.testclient import TestClient
from loguru import logger

from tests.ingestion.whatsapp_support import APP_SECRET, ENV, PHONE_NUMBER_ID

KEY = "synthetic/key+value=1"
MAIL_PASSWORD = "synthetic-mail-password"
ENDS_AT = datetime(2027, 2, 21, 14, 5, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
Answer = Callable[[httpx.Request], httpx.Response]


def graph(status: int, body: object) -> Answer:
    return lambda _: httpx.Response(status, json=body)


def accepted(ends_at: object) -> Answer:
    return graph(200, {"data": {"is_valid": True, "expires_at": ends_at}})


def refused(status: int, code: int) -> Answer:
    error = {"message": f"About {KEY}", "type": "OAuthException", "code": code}
    return graph(status, {"error": error})


def raises(error: Exception) -> Answer:
    def answer(_: httpx.Request) -> httpx.Response:
        raise error

    return answer


ENDS_IN_TIME = accepted(int(ENDS_AT.timestamp()))
REJECTED = refused(400, 190)


class MailProvider:
    """Accepts mail and drops a repeated idempotency key for 24 hours."""

    def __init__(self) -> None:
        self.now = ENDS_AT
        self.attempts = 0
        self.failure: Exception | None = None
        self.delivered: list[tuple[str, str, str]] = []
        self.delivered_at: list[datetime] = []
        self._seen: dict[str, datetime] = {}

    def __call__(self, *args: object, **kwargs: object) -> MailProvider:
        return self

    def __enter__(self) -> MailProvider:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def login(self, username: str, password: str) -> None:
        return None

    def mail(self, sender: str) -> tuple[int, bytes]:
        return 250, b"ok"

    def rcpt(self, recipient: str) -> tuple[int, bytes]:
        return 250, b"ok"

    def data(self, raw: str) -> tuple[int, bytes]:
        self.attempts += 1
        if self.failure is not None:
            raise self.failure
        message = message_from_string(raw)
        key = message["Resend-Idempotency-Key"]
        if key not in self._seen or self.now - self._seen[key] >= timedelta(hours=24):
            self._seen[key] = self.now
            text = message.get_payload()[0].get_payload(decode=True).decode()
            self.delivered.append((message["To"], message["Subject"], text))
            self.delivered_at.append(self.now)
        return 250, b"receipt"


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch, ingestion_env: None) -> MailProvider:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CUADRAO_WHATSAPP_ACCESS_TOKEN", KEY)
    monkeypatch.setenv(resend_email.SMTP_PASSWORD_ENV, MAIL_PASSWORD)
    monkeypatch.setenv("APP_ENV", "staging")
    provider = MailProvider()
    monkeypatch.setattr(resend_email.smtplib, "SMTP_SSL", provider)
    return provider


@pytest.fixture
def log() -> Iterator[list[tuple[str, str]]]:
    lines: list[tuple[str, str]] = []
    sink = logger.add(
        lambda m: lines.append((m.record["level"].name, str(m))), level="DEBUG"
    )
    yield lines
    logger.remove(sink)


def check(
    provider: MailProvider, answer: Answer, now: datetime, last_sent: str | None = None
) -> tuple[str | None, timedelta]:
    provider.now = now
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        return check_key(
            client,
            load_whatsapp_settings(),
            environment="production",
            now=now,
            last_sent=last_sent,
        )


def run_days(
    provider: MailProvider,
    answer_at: Callable[[datetime], Answer],
    start: datetime,
    until: datetime,
    lifetime: timedelta,
) -> list[datetime]:
    """Follow the waits the check asks for, each a little late, in processes that
    live ``lifetime`` and forget what they sent. Return when it asked."""

    late = itertools.cycle(timedelta(seconds=s) for s in (0, 40, 3, 25))
    now, restart, last_sent, asked = start, start + lifetime, None, []
    while now < until:
        asked.append(now)
        last_sent, wait = check(provider, answer_at(now), now, last_sent)
        now += wait + next(late)
        if now >= restart:
            now, restart, last_sent = restart, restart + lifetime, None
    return asked


@pytest.mark.parametrize("lifetime", [DAY * 99, DAY, HOUR * 5, HOUR * 23.5])
@pytest.mark.parametrize("phase", [HOUR * 0, HOUR / 60, HOUR * 7, HOUR * 23.99])
@pytest.mark.parametrize("down_for", [HOUR * 0, HOUR * 1, HOUR * 6])
def test_no_day_is_skipped_or_mailed_twice(
    provider: MailProvider, lifetime: timedelta, phase: timedelta, down_for: timedelta
) -> None:
    def answer_at(now: datetime) -> Answer:
        if (now - ENDS_AT) % DAY < down_for:
            return refused(503, 2)
        return ENDS_IN_TIME if now < ENDS_AT else REJECTED

    asked = run_days(
        provider, answer_at, ENDS_AT - 20 * DAY + phase, ENDS_AT + 3 * DAY, lifetime
    )

    assert [subject for _, subject, _ in provider.delivered] == [
        "WhatsApp key: 14 days left (production)",
        "WhatsApp key: 7 days left (production)",
        "WhatsApp key: 3 days left (production)",
        "WhatsApp key: 2 days left (production)",
        "WhatsApp key: 1 day left (production)",
        *["WhatsApp key: Meta rejects the key (production)"] * 4,
    ]
    assert [at.day for at in provider.delivered_at[5:]] == [21, 22, 23, 24]
    if lifetime > 23 * DAY:
        assert provider.attempts == len(provider.delivered)
        if not down_for:
            assert len(asked) <= 25


def test_a_second_check_on_the_same_day_does_not_mail_again(
    provider: MailProvider,
) -> None:
    now = ENDS_AT - 7 * DAY
    last_sent, _ = check(provider, ENDS_IN_TIME, now)
    check(provider, ENDS_IN_TIME, now + HOUR, last_sent)
    assert provider.attempts == 1


def test_the_mail_says_what_ends_where_and_what_to_do(provider: MailProvider) -> None:
    check(provider, ENDS_IN_TIME, ENDS_AT - 7 * DAY)
    [(recipient, _, text)] = provider.delivered
    assert recipient == resend_email.SUPPORT_EMAIL_ADDRESS
    assert text == (
        "The WhatsApp key ends within 7 days, on 2027-02-21 at 14:05 UTC.\n"
        "\n"
        "Environment: production\n"
        "Staging and production share one key, so this affects both.\n"
        "\n"
        "What to do:\n"
        "1. Create a new 60-day key in Meta.\n"
        "2. Replace CUADRAO_WHATSAPP_ACCESS_TOKEN in the API and the worker"
        " of both environments.\n"
        "3. Redeploy all four services."
    )


@pytest.mark.parametrize(
    "answer",
    [
        refused(400, 190),
        refused(401, 190),
        refused(401, 0),
        refused(400, 102),
        graph(200, {"data": {"is_valid": False, "error": {"code": 190}}}),
        graph(200, {"data": {"is_valid": False, "expires_at": 1}}),
    ],
)
def test_a_rejected_key_is_mailed(provider: MailProvider, answer: Answer) -> None:
    check(provider, answer, ENDS_AT)
    [(_, subject, text)] = provider.delivered
    assert subject == "WhatsApp key: Meta rejects the key (production)"
    assert text.startswith("Meta rejects the WhatsApp key.\n")


@pytest.mark.parametrize(
    "answer",
    [
        raises(httpx.ConnectTimeout("slow")),
        raises(httpx.ConnectError("down")),
        refused(500, 190),
        refused(503, 2),
        refused(429, 4),
        refused(400, 4),
        refused(403, 17),
        refused(500, 100),
        lambda _: httpx.Response(200, text="<html></html>"),
        lambda _: httpx.Response(302, headers={"location": "https://example.test"}),
        graph(200, []),
        graph(200, {"data": {"is_valid": True}}),
        accepted("soon"),
        accepted(10**30),
        accepted(None),
    ],
)
def test_an_unclear_answer_is_one_warning_and_no_mail(
    provider: MailProvider, log: list[tuple[str, str]], answer: Answer
) -> None:
    assert check(provider, answer, ENDS_AT - HOUR, "earlier") == ("earlier", HOUR)
    assert provider.attempts == 0
    assert [level for level, _ in log] == ["WARNING"]


@pytest.mark.parametrize("code", [2, 4, 17])
def test_a_limit_is_named_in_the_log(
    provider: MailProvider, log: list[tuple[str, str]], code: int
) -> None:
    check(provider, refused(400, code), ENDS_AT)
    [(_, line)] = log
    assert f"got no answer: status 400, code {code}\n" in line


@pytest.mark.parametrize("status", [400, 403])
def test_a_refused_question_has_its_own_warning_and_no_mail(
    provider: MailProvider, log: list[tuple[str, str]], status: int
) -> None:
    due = ENDS_AT - DAY
    last_sent, wait = check(provider, refused(status, 100), due, "earlier")
    assert last_sent == "earlier"
    assert (due + wait).date() == ENDS_AT.date()
    assert provider.attempts == 0
    [(level, line)] = log
    assert level == "WARNING"
    assert "WhatsApp key check refused: the key may not ask about itself" in line
    assert "got no answer" not in line


def test_a_key_without_an_end_date_is_never_mailed(
    provider: MailProvider, log: list[tuple[str, str]]
) -> None:
    check(provider, accepted(0), ENDS_AT)
    assert provider.attempts == 0
    assert "WARNING" not in [level for level, _ in log]


class Watch:
    """The running task, with each wait held until the test lets it end."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, answer: Answer) -> None:
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []
        self.world = SimpleNamespace(state=SimpleNamespace())
        self._waiting, self._elapsed = asyncio.Event(), asyncio.Event()

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return answer(request)

        with_fake_meta(monkeypatch, record)
        monkeypatch.setattr(asyncio, "sleep", self._sleep)

    async def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self._waiting.set()
        await self._elapsed.wait()
        self._elapsed.clear()

    def start(self) -> asyncio.Task[None] | None:
        whatsapp_key_notice.start_whatsapp_key_notice(self.world)
        return self.world.state.whatsapp_key_notice_task

    async def first_check(self) -> None:
        await asyncio.wait_for(self._waiting.wait(), timeout=5)
        self._waiting.clear()

    async def next_check(self) -> None:
        self._elapsed.set()
        await self.first_check()

    async def stop(self) -> None:
        await whatsapp_key_notice.stop_whatsapp_key_notice(self.world)


def with_fake_meta(monkeypatch: pytest.MonkeyPatch, answer: Answer) -> None:
    monkeypatch.setattr(
        whatsapp_key_notice,
        "httpx",
        SimpleNamespace(
            Client=lambda: httpx.Client(transport=httpx.MockTransport(answer))
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer,mail_failure",
    [
        (REJECTED, None),
        (ENDS_IN_TIME, None),
        (refused(500, 2), None),
        (raises(httpx.LocalProtocolError(f"Illegal header value b'Bearer {KEY}'")), None),
        (raises(RuntimeError(f"unexpected {KEY}")), None),
        (REJECTED, OSError(f"mail refused {KEY}")),
    ],
)
async def test_the_key_reaches_only_the_request_to_meta(
    provider: MailProvider,
    log: list[tuple[str, str]],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    answer: Answer,
    mail_failure: Exception | None,
) -> None:
    for name in (None, "httpx", "httpcore"):
        caplog.set_level(logging.DEBUG, logger=name)
    provider.failure = mail_failure
    monkeypatch.setattr(whatsapp_key_notice, "utcnow", lambda: ENDS_AT - DAY)
    watch = Watch(monkeypatch, answer)
    watch.start()
    await watch.first_check()
    await watch.stop()

    [request] = watch.requests
    assert request.url.host == "graph.facebook.com"
    assert request.url.params["input_token"] == KEY
    seen = "\n".join(
        [
            caplog.text,
            *(line for _, line in log),
            *(part for mail in provider.delivered for part in mail),
        ]
    )
    assert "WhatsApp key" in seen
    for private in (
        KEY,
        quote(KEY, safe=""),
        quote_plus(KEY),
        APP_SECRET,
        PHONE_NUMBER_ID,
        MAIL_PASSWORD,
    ):
        assert private not in seen


@pytest.mark.asyncio
async def test_it_asks_once_a_day_and_retries_after_an_hour(
    provider: MailProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    now, answer = ENDS_AT, REJECTED
    monkeypatch.setattr(whatsapp_key_notice, "utcnow", lambda: now)
    watch = Watch(monkeypatch, lambda request: answer(request))
    provider.failure = OSError("mail server down")
    task = watch.start()
    await watch.first_check()
    assert (provider.attempts, provider.delivered) == (1, [])

    provider.failure = None
    now += HOUR
    await watch.next_check()
    assert [subject for _, subject, _ in provider.delivered] == [
        "WhatsApp key: Meta rejects the key (staging)"
    ]

    answer = refused(503, 2)
    await watch.next_check()
    assert [request.url.path for request in watch.requests] == ["/v23.0/debug_token"] * 3
    minute_into_next_day = timedelta(hours=8, minutes=56).total_seconds()
    assert watch.waits == [3600, minute_into_next_day, 3600]
    assert provider.attempts == 2

    await watch.stop()
    assert task.done()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing,warned",
    [
        ("CUADRAO_WHATSAPP_INTAKE_ENABLED", False),
        ("CUADRAO_WHATSAPP_ACCESS_TOKEN", False),
        ("CUADRAO_WHATSAPP_APP_SECRET", False),
        (resend_email.SMTP_PASSWORD_ENV, True),
    ],
)
async def test_without_everything_it_needs_no_task_runs(
    provider: MailProvider,
    log: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
    warned: bool,
) -> None:
    monkeypatch.setenv(missing, "")
    watch = Watch(monkeypatch, REJECTED)
    assert watch.start() is None
    assert [missing in line for _, line in log] == ([True] if warned else [])
    await watch.stop()


def test_the_api_starts_and_answers_while_meta_hangs(
    provider: MailProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked, release, answered = (threading.Event() for _ in range(3))

    def hang(_: httpx.Request) -> httpx.Response:
        asked.set()
        release.wait(5)
        answered.set()
        return httpx.Response(500)

    monkeypatch.setenv("APP_ENV", "test")
    with_fake_meta(monkeypatch, hang)
    try:
        with TestClient(app) as client:
            assert asked.wait(5)
            assert client.get("/health").status_code == 200
            assert not answered.is_set()
            release.set()
    finally:
        release.set()
    assert app.state.whatsapp_key_notice_task is None
