"""Retention for milestone claims created before guest access was retired."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def purge_expired_milestones(
    client: Any,
    *,
    before: datetime | None = None,
) -> int:
    """Delete claims whose retention has lapsed. Returns the row count."""
    at = before or datetime.now(timezone.utc)
    purged = client.rpc(
        "purge_expired_guest_funnel_milestones",
        {"p_before": at.isoformat()},
    ).execute()
    return int(getattr(purged, "data", 0) or 0)
