"""What a failed receipt read is, and how long its next take waits.

``classify`` is the one place a failure gets its kind. ``retry_wait`` is the
one place the numbers in ``config`` become a wait. A transient failure is
taken again through the queue. A database that cannot answer is not a failed
read: ``answer_kept`` tries the ending again, and the sweep takes over what
it leaves. Every other kind ends the read at once.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Literal, TypeVar

import httpx
import psycopg
from loguru import logger

from argus.domain.ingestion.documents.config import (
    ANSWER_RETRY_SECONDS,
    MAX_PROVIDER_CALLS,
    RETRY_BASE_SECONDS,
    RETRY_FACTOR,
    RETRY_MAX_WAIT_SECONDS,
    call_lease,
)
from argus.domain.ingestion.documents.models import PreparationJob
from argus.llm.openrouter_transport import IncompleteAnswer, timed_out

# transient: the provider may answer next time (a timeout, an interrupted
# connection, an answer it broke off, a 5xx, a 429). paused: the breaker held
# the read back before it was sent. config: our key or model is wrong, so no
# receipt can be read. permanent: this receipt cannot be read as it is.
# database: our database could not answer. The receipt did not fail, so the
# take settles nothing and the sweep takes the read again.
FailureKind = Literal["transient", "paused", "config", "permanent", "database"]

READS_PAUSED = "document_reads_paused"
# The reader's answer reached the output cap: its finish reason was "length".
# The same file reaches the cap again, so this read repeats: see ``repeats``.
ANSWER_CUT_OFF = "document_answer_cut_off"
# What a finish reason other than "stop" means. Any reason not named here (a
# filter, a reason we do not know) is an answer that came back wrong.
_CUT_OFF_REASON = "length"
# The provider failed while it answered, and may answer next time.
_BROKEN_OFF_REASON = "error"
# The file itself cannot be read as it is: the same bytes fail the same way.
UNREADABLE_FILE = frozenset(
    {
        "invalid_document",
        "empty_document",
        "encrypted_document",
        "unsupported_image_frames",
        "unsupported_media_type",
        "document_too_large",
        "document_page_limit",
        "document_text_limit",
        "document_memory_limit",
        "document_empty",
        "document_row_limit",
        "document_cell_limit",
        "document_archive_limit",
        "unsupported_spreadsheet_content",
        "spreadsheet_formula_unsupported",
        "document_email_limit",
        "unsupported_email_attachment",
    }
)
# The codes of a read no other read follows. A file whose stored copy is gone
# cannot be read at all.
NEVER_READ_AGAIN = UNREADABLE_FILE | {ANSWER_CUT_OFF, "document_source_unavailable"}
# The reason of a read that waited past its deadline with the service
# unavailable. The receipt itself did not fail, so this code must never count
# against the person's own "Leer de nuevo".
READ_DEADLINE_PASSED = "document_read_deadline_passed"
# The searchable tag of the error log a config failure writes.
CONFIG_ALERT = "document_read_config_alert"
_CONFIG_CODES = frozenset({"missing_vision_model", "missing_api_key", "missing_model"})
_TRANSIENT_STATUS = frozenset({408, 429})
_CONFIG_STATUS = frozenset({401, 403})
_Written = TypeVar("_Written")
# The wait between two tries. Tests run it on their own clock.
pause = asyncio.sleep


@dataclass(frozen=True)
class ReadFailure:
    kind: FailureKind
    # Seconds the provider (``Retry-After``) or the breaker asks the next take
    # to wait.
    wait_seconds: float | None = None


@dataclass(frozen=True)
class Requeue:
    """The next take of a read whose failure the queue takes again.
    ``charged`` is false for a read the breaker held back."""

    wait_seconds: float
    charged: bool


def _retry_after(response: object) -> float | None:
    headers = getattr(response, "headers", None)
    value = headers.get("retry-after") if headers is not None else None
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        seconds = (moment - datetime.now(timezone.utc)).total_seconds()
    return max(seconds, 0.0) if seconds == seconds else None


def _ended_by(error: BaseException, reason: str) -> bool:
    return isinstance(error, IncompleteAnswer) and error.finish_reason == reason


def provider_failure_code(error: BaseException) -> str:
    """The code a read ends on when its provider call raised ``error``."""
    if _ended_by(error, _CUT_OFF_REASON):
        return ANSWER_CUT_OFF
    return "extraction_provider_failed"


def read_once_more(error: BaseException) -> bool:
    """Whether a take makes its provider call once more, at once, after
    ``error``: the provider gave up before a whole answer, by a timeout or by
    breaking the answer off."""
    return timed_out(error) or _ended_by(error, _BROKEN_OFF_REASON)


def repeats(code: str | None) -> bool:
    """Whether a read that ended on ``code`` ends the same way every time the
    same file is read, or cannot be made. Nothing reads such a file again: no
    take of the queue, no "Leer de nuevo" of a person and no request to
    prepare it. A provider read that ends so keeps what its DGII QR stated,
    since no later read will decode it."""
    return code in NEVER_READ_AGAIN


def classify(error: BaseException) -> ReadFailure:
    """The kind of a failed read. An error that already carries its kind keeps
    it. A database that cannot answer is its own kind. A coded refusal of ours
    is permanent unless it names our own setup. A raw provider error is
    transient only when the provider may answer next time; an answer that came
    back wrong or cut off at the output cap is never read again."""

    carried = getattr(error, "read_failure", None)
    if isinstance(carried, ReadFailure):
        return carried
    if database_down(error):
        return ReadFailure("database")
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return ReadFailure("config" if code in _CONFIG_CODES else "permanent")
    if read_once_more(error):
        return ReadFailure("transient")
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        if status in _TRANSIENT_STATUS or status >= 500:
            return ReadFailure("transient", _retry_after(response))
        return ReadFailure("config" if status in _CONFIG_STATUS else "permanent")
    if isinstance(error, httpx.TransportError):
        return ReadFailure("transient")
    return ReadFailure("permanent")


def database_down(error: BaseException) -> bool:
    """Whether ``error`` is our database failing to answer: no free
    connection, a lost one, or a statement it stopped."""
    return isinstance(error, psycopg.OperationalError)


async def answer_kept(
    write: Callable[[], Awaitable[_Written]],
    clock: Callable[[], datetime],
    answered_at: datetime,
    connection_id: str,
) -> _Written:
    """Run the write that records what the provider answered at
    ``answered_at``: the read, or the reason it ended. While the database
    cannot answer, the write is tried again, with nothing held between tries.
    The tries stop ``call_lease`` after the answer. The lease that fences the
    write counts from the call's admission, so it can end first."""
    until = answered_at + call_lease()
    while True:
        try:
            return await write()
        except Exception as error:
            if not database_down(error) or clock() >= until:
                raise
            logger.warning(
                "document_answer_waits connection_id={} failure_mode={}",
                connection_id,
                type(error).__name__,
            )
        await pause(ANSWER_RETRY_SECONDS)


def provider_answered(error: BaseException) -> bool:
    """Whether a sent call that ended in ``error`` was answered. Only a
    failure for now is the provider failing. Every other kind is an answer: a
    refusal, an answer that came back wrong, and a refused key (401, 403). A
    refused key is ours to fix and has its own alert; the provider answered
    it, so it never counts toward opening the breaker and it closes the
    breaker when the probe gets it."""
    return classify(error).kind != "transient"


def retry_wait(
    calls: int,
    waited: float,
    asked: float | None = None,
    rand: Callable[[], float] = random.random,
) -> float | None:
    """Seconds until the next take of a read that made ``calls`` provider
    calls and already waited ``waited`` seconds, or ``None`` when it gets no
    more. Half of each step is fixed and half random. A wait the provider
    ``asked`` for is never cut short: a read that cannot wait that long inside
    the total stops instead."""

    if calls >= MAX_PROVIDER_CALLS:
        return None
    step = RETRY_BASE_SECONDS * RETRY_FACTOR ** max(calls - 1, 0)
    wait = max(step / 2 + rand() * step / 2, asked or 0.0)
    return wait if waited + wait <= RETRY_MAX_WAIT_SECONDS else None


def next_take(
    failure: ReadFailure,
    attempt_id: str | None,
    job_of: Callable[[], PreparationJob | None],
) -> Requeue | None:
    """The next take of a worker's read that failed for now, or ``None`` when
    the failure ends it. Only a take the queue recorded (``attempt_id``) can
    wait in the queue."""
    if attempt_id is None:
        return None
    if failure.kind == "paused":
        return Requeue(failure.wait_seconds or 0.0, charged=False)
    if failure.kind != "transient":
        return None
    job = job_of()
    if job is None or job.attempt_id != attempt_id:
        return None
    wait = retry_wait(job.provider_calls, job.retry_waited, failure.wait_seconds)
    return None if wait is None else Requeue(wait, charged=True)


def held_back(error: Exception, wait: timedelta) -> Exception:
    """Mark ``error`` as a read the breaker held back, asking again after
    ``wait``."""
    error.read_failure = ReadFailure("paused", max(wait.total_seconds(), 0.0))
    return error


def alert_config(connection_id: str, code: str, error: BaseException) -> None:
    """The alert for a failure that is ours: one error log under one tag."""
    logger.error(
        CONFIG_ALERT + " connection_id={} code={} http_status={}",
        connection_id,
        code,
        getattr(getattr(error, "response", None), "status_code", None),
    )
