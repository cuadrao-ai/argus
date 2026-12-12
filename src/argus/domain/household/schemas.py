"""Account reference for stored Household cleanup."""

from pydantic import BaseModel


class OwnedAccountRef(BaseModel):
    """Minimal account facts needed to validate and project a grant."""

    id: str
    user_id: str
    type: str
    currency: str
    nickname: str | None
    archived: bool
    ownership_share_bps: int
