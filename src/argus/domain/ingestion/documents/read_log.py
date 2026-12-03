"""The log lines of a read, under the document's id. One line per take of a
read: how its last provider call finished, what its calls cost and how long
they took. A take that failed and a take that read the document log the same
fields, so no cost is logged without its document. A read the queue takes
again logs one line for each take, each with its own calls. Then one line when
the read ends and the person sees its result: where the time went since the
read was asked for."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from loguru import logger

_MS = timedelta(milliseconds=1)
# Each gap runs from the moment before it to its own, so they add up to
# ``saved_to_ready``.
GAPS = (
    "saved_to_pulled",
    "pulled_to_provider_start",
    "provider_ms",
    "provider_end_to_ready",
)


@dataclass(frozen=True)
class ReadTimes:
    """The moments one read passed, on the hub clock. ``saved`` is when the
    read was asked for: the upload, for the read an upload starts. ``pulled``
    is when a worker took its last take, ``sent`` and ``answered`` bound that
    take's provider call. None is a moment the read never reached."""

    saved: datetime
    pulled: datetime | None = None
    sent: datetime | None = None
    answered: datetime | None = None


def elapsed_ms(start: datetime, end: datetime) -> int:
    return (end - start) // _MS


def _total(values: list[object]) -> float | int | None:
    """The sum of what the read's calls reported; None when none reported it."""
    known = [
        value
        for value in values
        if isinstance(value, int | float) and not isinstance(value, bool)
    ]
    return sum(known) if known else None


def log_read(
    connection_id: str,
    metadata: Mapping[str, object],
    duration_ms: int | None,
    *,
    code: str | None = None,
    kind: str | None = None,
    retry_in_s: float | None = None,
) -> None:
    """Log the end of one take from the route receipts in its ``metadata``. A
    failed take names its ``code`` and ``kind``; a take with no code read the
    document. ``retry_in_s`` is the wait before the queue takes a failed read
    again: such a take is ``document_take_failed``, and the read has not
    failed. None when the failure ended the read. The message repeats every
    field, since the host shows only the message."""
    receipts = [
        receipt
        for receipt in metadata.get("route_receipts") or ()
        if isinstance(receipt, Mapping)
    ]
    usage = [receipt.get("token_usage") or {} for receipt in receipts]
    fields = {
        "connection_id": connection_id,
        **({} if code is None else {"code": code, "kind": kind}),
        "finish_reason": receipts[-1].get("finish_reason") if receipts else None,
        "prompt_tokens": _total([calls.get("prompt_tokens") for calls in usage]),
        "completion_tokens": _total([calls.get("completion_tokens") for calls in usage]),
        "reasoning_tokens": _total([calls.get("reasoning_tokens") for calls in usage]),
        "cost_usd": _total([receipt.get("usage_cost_usd") for receipt in receipts]),
        "duration_ms": duration_ms,
        **({} if code is None else {"retry_in_s": retry_in_s}),
    }
    if code is None:
        event = "document_read_succeeded"
    elif retry_in_s is None:
        event = "document_read_failed"
    else:
        event = "document_take_failed"
    text = " ".join(f"{name}={value}" for name, value in fields.items())
    logger.bind(**fields).log("INFO" if code is None else "WARNING", f"{event} {text}")


def log_ready(
    connection_id: str,
    times: ReadTimes,
    ready: datetime,
    *,
    attempt: int,
    code: str | None = None,
) -> None:
    """Log the end of a read at ``ready``: read, or failed on ``code``. Every
    moment is counted in whole ms from ``saved``, so the gaps add up exactly.
    A gap next to a moment the read never reached is None."""
    moments = (times.saved, times.pulled, times.sent, times.answered, ready)
    at = [None if moment is None else elapsed_ms(times.saved, moment) for moment in moments]
    fields = {
        "connection_id": connection_id,
        "outcome": "read" if code is None else "failed",
        **({} if code is None else {"code": code}),
        "attempt": attempt,
        **{
            gap: None if start is None or end is None else end - start
            for gap, start, end in zip(GAPS, at[:-1], at[1:], strict=True)
        },
        "saved_to_ready": at[-1],
    }
    text = " ".join(f"{name}={value}" for name, value in fields.items())
    logger.bind(**fields).info(f"document_ready {text}")
