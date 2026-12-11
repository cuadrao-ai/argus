"""Stored household records and wire schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Permission = Literal["view", "edit"]
HouseholdStatus = Literal["active", "closed"]
MemberRole = Literal["admin", "member"]


class CreateHouseholdRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=80)
    display_name: str = Field(default="Member", min_length=1, max_length=60)


class MemberRecord(BaseModel):
    membership_id: str
    display_name: str
    is_self: bool = False
    is_admin: bool = False
    user_id: str
    role: MemberRole
    joined_at: datetime


class Recipient(BaseModel):
    membership_id: str
    permission: Permission = "view"


class AccountShare(BaseModel):
    account_id: str
    recipients: list[Recipient]


class InvitationMetadata(BaseModel):
    id: str
    expires_at: datetime
    state: Literal["pending", "accepted", "revoked", "expired"]
    token: None = None


class AcceptanceResult(BaseModel):
    household_id: str
    membership_id: str
    state: Literal["active", "departed"]


class CommandResult(BaseModel):
    household_id: str
    membership_id: str | None = None
    state: Literal["active", "departed"]
    replayed: bool
    invitation: InvitationCreated | None = None


class HouseholdRecord(BaseModel):
    version: int
    membership_id: str | None = None
    admin_membership_id: str | None = None
    invitations: list[InvitationMetadata] = Field(default_factory=list)
    shares: list[AccountShare] = Field(default_factory=list)
    id: str
    name: str | None
    status: HouseholdStatus
    admin_user_id: str | None
    created_by: str | None
    created_at: datetime
    closed_at: datetime | None
    members: list[MemberRecord]


class InvitationCreated(BaseModel):
    """Token, code and link are returned once; a replay carries none of them."""

    id: str
    household_id: str
    expires_at: datetime
    token: str | None
    state: str = "pending"
    code: str | None = None
    link: str | None = None


class AccountGrantRecord(BaseModel):
    id: str
    household_id: str
    account_id: str
    owner_user_id: str
    owner_membership_id: str
    recipient_membership_id: str
    permission: Permission
    created_at: datetime
    revoked_at: datetime | None = None


CommandResult.model_rebuild()
