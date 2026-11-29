"""Retention for historical visitor usage counters."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def purge_expired_visitor_usage(
    client: Any,
    *,
    before: datetime | None = None,
) -> int:
    """Delete counters whose window has passed. Returns the row count."""
    at = before or datetime.now(timezone.utc)
    purged = client.rpc(
        "purge_expired_visitor_usage",
        {"p_before": at.isoformat()},
    ).execute()
    return int(getattr(purged, "data", 0) or 0)
