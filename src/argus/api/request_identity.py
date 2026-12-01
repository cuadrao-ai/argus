"""Who is calling: one local token check and one account read per request.

The token is checked against the published key set (``access_tokens``). One
statement on the warm pool then reads every account fact admission needs, and
``judge`` decides from those facts alone. ``current_user`` and the
account-deletion door both come here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

import psycopg
from fastapi import Request
from loguru import logger

from argus.api.access_tokens import TokenRefused, UserId, VerifiedToken
from argus.api.server_timing import AUTH_DB, AUTH_VERIFY, timed

if TYPE_CHECKING:
    from argus.domain.supabase_gateway import SupabaseGateway

_ACQUIRE_TIMEOUT_SECONDS = 2.0

# A deletion run keeps its user_id only while it is in flight (the table's
# check constraint), so a row for this user is a run in flight.
_ACCOUNT_FACTS_SQL = """
select
    u.email,
    u.raw_user_meta_data,
    u.is_anonymous,
    u.deleted_at is not null,
    coalesce(u.banned_until > clock_timestamp(), false),
    exists (
        select 1
        from auth.sessions as s
        where s.id = %s
          and s.user_id = u.id
          and (s.not_after is null or s.not_after > clock_timestamp())
    ),
    exists (
        select 1 from argus_private.account_placeholders as p where p.id = u.id
    ),
    exists (
        select 1 from argus_private.account_deletion_runs as r where r.user_id = u.id
    )
from auth.users as u
where u.id = %s
"""


class Door(Enum):
    APP = "app"
    # POST /account/delete alone admits a person whose deletion run is in
    # flight, so a retry resumes their own run.
    ACCOUNT_DELETION = "account_deletion"


@dataclass(frozen=True)
class AccountFacts:
    user_id: UserId
    email: str | None
    anonymous: bool
    soft_deleted: bool
    banned: bool
    session_live: bool
    placeholder: bool
    deletion_in_flight: bool
    user_metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Admitted:
    user_id: UserId
    email: str
    user_metadata: Mapping[str, Any]

    def as_auth_user(self) -> dict[str, Any]:
        """The sign-in service's user shape, which profile creation reads."""
        return {
            "id": str(self.user_id),
            "email": self.email,
            "is_anonymous": False,
            "user_metadata": dict(self.user_metadata),
        }


@dataclass(frozen=True)
class DeletionRequester:
    user_id: UserId


RefusalReason = Literal[
    "token",
    "no_account",
    "session_ended",
    "placeholder",
    "deletion_in_flight",
    "soft_deleted",
    "banned",
    "anonymous",
    "no_email",
]


@dataclass(frozen=True)
class Refused:
    reason: RefusalReason

    @property
    def registered_account_required(self) -> bool:
        return self.reason in ("anonymous", "no_email")


Identity = Admitted | DeletionRequester | Refused


class AccountFactsUnavailable(RuntimeError):
    """The account facts could not be read, so the request cannot be judged."""


def judge(facts: AccountFacts | None, door: Door) -> Identity:
    if facts is None:
        return Refused("no_account")
    if not facts.session_live:
        return Refused("session_ended")
    if facts.placeholder:
        return Refused("placeholder")
    if facts.deletion_in_flight:
        if door is Door.ACCOUNT_DELETION:
            return DeletionRequester(facts.user_id)
        return Refused("deletion_in_flight")
    if facts.soft_deleted:
        return Refused("soft_deleted")
    if facts.banned:
        return Refused("banned")
    if facts.anonymous:
        return Refused("anonymous")
    if not facts.email:
        return Refused("no_email")
    return Admitted(facts.user_id, facts.email, facts.user_metadata)


def resolve_identity(
    request: Request, gateway: SupabaseGateway, token: str, door: Door
) -> Identity:
    with timed(request, AUTH_VERIFY):
        verified = gateway.token_verifier.verify(token)
    if isinstance(verified, TokenRefused):
        # An expired token is routine; any other refusal can mean a wrong
        # issuer or key set, which would refuse everyone.
        if verified.reason != "expired":
            logger.warning("Sign-in token refused: {}", verified.reason)
        return Refused("token")
    with timed(request, AUTH_DB):
        try:
            facts = read_account_facts(gateway.history_reader.pool, verified)
        except Exception as exc:
            logger.warning("Account facts read failed: {}", type(exc).__name__)
            raise AccountFactsUnavailable from exc
    return judge(facts, door)


def read_account_facts(pool: Any, token: VerifiedToken) -> AccountFacts | None:
    row = read_one_row(pool, _ACCOUNT_FACTS_SQL, (token.session_id, token.user_id))
    if row is None:
        return None
    email, metadata, anonymous, soft_deleted, banned, live, placeholder, deleting = row
    return AccountFacts(
        user_id=token.user_id,
        email=email,
        anonymous=anonymous,
        soft_deleted=soft_deleted,
        banned=banned,
        session_live=live,
        placeholder=placeholder,
        deletion_in_flight=deleting,
        user_metadata=metadata if isinstance(metadata, dict) else {},
    )


def read_one_row(
    pool: Any, query: str, params: tuple[Any, ...]
) -> tuple[Any, ...] | None:
    """Run one read on the shared pool and return its first row.

    The pool does not test a connection before it hands it out. When the
    server has closed the held connection, the read runs once more on a new
    one. A timeout or a query error on a live connection is raised as is."""
    with pool.connection(timeout=_ACQUIRE_TIMEOUT_SECONDS) as connection:
        try:
            return _first_row(connection, query, params)
        except psycopg.OperationalError as exc:
            if not connection.broken:
                raise
            error_name = type(exc).__name__
    logger.warning(
        "Session pool connection was closed ({}); reading once more on a new one",
        error_name,
    )
    with pool.connection(timeout=_ACQUIRE_TIMEOUT_SECONDS) as connection:
        return _first_row(connection, query, params)


def _first_row(
    connection: Any, query: str, params: tuple[Any, ...]
) -> tuple[Any, ...] | None:
    with connection.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchone()
