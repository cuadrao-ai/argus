"""One stand-in for the sign-in check, shared by every API test."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import UUID

from argus.api.access_tokens import UserId
from argus.api.account_access import AdmissionPolicy
from argus.api.business_spaces import business_access
from argus.api.request_identity import AccountFacts, Door, Identity, Refused, judge
from fastapi import Request


class SignedInAccounts:
    """Stands in for the token check and the account-facts read.

    A token added here signs in as its account. Any other token is refused
    like an invalid one. ``judge`` still decides, so a test sees the real
    refusal for an anonymous, emailless, locked or unlisted account. The
    allowlist row and the Business admission come from the doubles sign-in
    reads, so a test sets each fact once. No profile row is read, so the
    gateway's profile creation answers every request."""

    def __init__(self) -> None:
        self._facts: dict[str, AccountFacts] = {}
        self.calls = 0

    def add(
        self,
        token: str,
        *,
        user_id: str,
        email: str | None,
        anonymous: bool = False,
        deletion_in_flight: bool = False,
        user_metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self._facts[token] = AccountFacts(
            user_id=UserId(UUID(user_id)),
            email=email,
            anonymous=anonymous,
            soft_deleted=False,
            banned=False,
            session_live=True,
            placeholder=False,
            deletion_in_flight=deletion_in_flight,
            user_metadata=dict(user_metadata or {}),
        )

    def end_session(self, token: str) -> None:
        self._facts[token] = replace(self._facts[token], session_live=False)

    def resolve(
        self,
        request: Request,
        gateway: Any,
        token: str,
        door: Door,
        policy: AdmissionPolicy,
    ) -> Identity:
        self.calls += 1
        facts = self._facts.get(token)
        if facts is None:
            return Refused("token")
        if facts.email:
            business = business_access()
            facts = replace(
                facts,
                allowlist=gateway.private_alpha_entry(facts.email),
                business_admits=policy.business_can_admit
                and business is not None
                and business.admits_email(facts.email),
            )
        return judge(facts, door, policy)
