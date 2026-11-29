"""Read-only proof for an emailed Business invitation, not account admission."""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Literal, TypedDict

from argus.domain.business.roles import BusinessRole
from argus.domain.ingestion.secrets import SecretBox, SecretBoxUnavailable


class InvitationLanding(TypedDict):
    business_name: str
    inviter_name: str
    role: BusinessRole
    state: Literal["pending"]
    expires_at: datetime


def landing_code(invite_id: str, expires_at: datetime) -> str | None:
    try:
        box = SecretBox.from_env()
    except SecretBoxUnavailable:
        return None
    expiry = expires_at.astimezone(timezone.utc).isoformat()
    return box.digest(f"{invite_id}:{expiry}", purpose="business-invite-landing:v1")


def verifies_landing_code(code: str, invite_id: str, expires_at: datetime) -> bool:
    expected = landing_code(invite_id, expires_at)
    return expected is not None and hmac.compare_digest(code, expected)
