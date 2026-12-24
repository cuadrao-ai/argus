from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import Request
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.api.schemas import AccountCapabilities

_TRUE_VALUES = {"1", "true", "yes", "on"}


def public_account_access_enabled() -> bool:
    return (
        os.getenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "").strip().lower()
        in _TRUE_VALUES
    )


class PersonalInvitationsSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: bool = Field(default=False, validation_alias="CUADRAO_PERSONAL_INVITATIONS_ENABLED")
    notice_daily_limit: int = Field(
        default=50, ge=0, validation_alias="CUADRAO_ACCESS_REQUEST_NOTICE_DAILY_LIMIT"
    )


def personal_invitations_settings() -> PersonalInvitationsSettings:
    try:
        settings = PersonalInvitationsSettings()
        return settings.model_copy(update={"enabled": False}) if public_account_access_enabled() else settings
    except ValidationError:
        return PersonalInvitationsSettings.model_construct(enabled=False, notice_daily_limit=0)


ADMITTED_ROLES = frozenset({"admin", "developer", "user"})
_ADMIN_ROLES = frozenset({"admin", "developer"})


@dataclass(frozen=True)
class AllowlistEntry:
    role: str
    disabled: bool

    @property
    def active(self) -> bool:
        return not self.disabled and self.role in ADMITTED_ROLES

    @property
    def admin(self) -> bool:
        return self.active and self.role in _ADMIN_ROLES


@dataclass(frozen=True)
class AdmissionPolicy:
    public_signup: bool
    business_invites: bool

    @classmethod
    def from_settings(cls) -> AdmissionPolicy:
        # business.config reaches api.dependencies, which imports this module.
        from argus.domain.business.config import business_invite_admission_enabled

        return cls(
            public_signup=public_account_access_enabled(),
            business_invites=business_invite_admission_enabled(),
        )

    @property
    def business_can_admit(self) -> bool:
        return self.business_invites and not self.public_signup


def admits(
    entry: AllowlistEntry | None, policy: AdmissionPolicy, business_admits: bool
) -> bool:
    """Whether this email may sign up, sign in and keep a session."""
    if policy.public_signup:
        return entry is None or not entry.disabled
    if entry is not None and entry.active:
        return True
    if entry is not None and entry.disabled:
        return False
    return policy.business_can_admit and business_admits


def standing(entry: AllowlistEntry | None, policy: AdmissionPolicy) -> bool:
    """Whether the person may start a Business: admitted without a Business's help."""
    return not policy.business_invites or admits(entry, policy, business_admits=False)


class AllowlistReader(Protocol):
    def private_alpha_entry(self, email: str) -> AllowlistEntry | None: ...


class BusinessAdmission(Protocol):
    def admits_email(self, email: str) -> bool: ...


def permanent_account_access_allowed(
    gateway: AllowlistReader,
    email: str,
    business: BusinessAdmission | None,
) -> bool:
    policy = AdmissionPolicy.from_settings()
    business_admits = (
        policy.business_can_admit and business is not None and business.admits_email(email)
    )
    return admits(gateway.private_alpha_entry(email), policy, business_admits)


@dataclass(frozen=True)
class AccountContext:
    user_id: str
    capabilities: AccountCapabilities
    standing: bool = True
    admin: bool = False
    kind: Literal["registered"] = "registered"


def registered_capabilities() -> AccountCapabilities:
    return AccountCapabilities(
        can_create_additional_conversation=True,
        can_manage_conversation=True,
        can_save_decision=True,
        can_manage_account=True,
        can_use_omnisearch=True,
        can_search_current_workspace=True,
        can_use_grounded_discovery=True,
        can_submit_feedback=True,
    )


def registered_account_context(
    user_id: str, *, standing: bool = True, admin: bool = False
) -> AccountContext:
    return AccountContext(
        user_id=user_id, capabilities=registered_capabilities(), standing=standing, admin=admin
    )


def store_account_context(request: Request, context: AccountContext) -> None:
    request.state.account_context = context


def account_context(request: Request) -> AccountContext:
    context = getattr(request.state, "account_context", None)
    if not isinstance(context, AccountContext):
        raise RuntimeError("Verified account context was not established.")
    return context
