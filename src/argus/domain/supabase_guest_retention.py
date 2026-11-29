from __future__ import annotations

from datetime import datetime

from argus.domain.guest_funnel_milestones import purge_expired_milestones
from argus.domain.visitor_usage import purge_expired_visitor_usage


class GuestRetentionMixin:
    """Maintain expiry of records created before anonymous sign-in was retired."""

    def claim_expired_guest_workspaces(
        self,
        *,
        limit: int,
        dry_run: bool,
    ) -> list[dict[str, object]]:
        result = self.client.rpc(
            "claim_expired_guest_workspaces",
            {
                "p_limit": limit,
                "p_dry_run": dry_run,
            },
        ).execute()
        data = result.data or []
        if isinstance(data, dict):
            return [dict(data)]
        return [dict(row) for row in data]

    def purge_expired_visitor_usage(self, *, before: datetime | None = None) -> int:
        return purge_expired_visitor_usage(self.client, before=before)

    def purge_expired_guest_funnel_milestones(
        self,
        *,
        before: datetime | None = None,
    ) -> int:
        return purge_expired_milestones(self.client, before=before)
