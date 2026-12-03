"""The one log line of a read that ended: how its last provider call finished,
what its calls cost and how long they took, under the document's id. A failed
read and a read that succeeded log the same fields, so no cost is logged
without its document."""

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
) -> None:
    """Log the end of one read from the route receipts in its ``metadata``. A
    failed read names its ``code`` and ``kind``; a read with no code succeeded.
    The message repeats every field, since the host shows only the message."""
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
        "cost_usd": _total([receipt.get("usage_cost_usd") for receipt in receipts]),
        "duration_ms": duration_ms,
    }
    event = "document_read_succeeded" if code is None else "document_read_failed"
    text = " ".join(f"{name}={value}" for name, value in fields.items())
    logger.bind(**fields).log("INFO" if code is None else "WARNING", f"{event} {text}")
