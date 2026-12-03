"""The one log line of a take of a read: how its last provider call finished,
what its calls cost and how long they took, under the document's id. A take
that failed and a take that read the document log the same fields, so no cost
is logged without its document. A read the queue takes again logs one line
for each take, each with its own calls."""

from __future__ import annotations

from collections.abc import Mapping

from loguru import logger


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
