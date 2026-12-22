"""Canonical Business memberships, explicit invitations and legacy projections."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from argus.domain.business.contracts.actions import canonical_input_hash
from argus.domain.business.contracts.authority import ActorProvenance
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.invite_sends import (
    DAILY_WINDOW,
    InviteSendLimits,
    ResendRefusal,
    resend_refusal,
)
from argus.domain.business.memberships import (
    LIVE_INVITE,
    DeliveryState,
    InvitationCommandResult,
    InviteSendRefused,
    MembershipError,
    PostgresMembershipCommands,
    RecipientInvitation,
)
from argus.domain.business.notifications.store import InMemoryNotificationStore
from argus.domain.business.people import profile_name
from argus.domain.business.roles import (
    ROLE_PERMISSIONS,
    BusinessRole,
    legacy_capabilities,
    legacy_role,
)
from argus.domain.email_address import MAX_EMAIL_LENGTH
from argus.domain.request_reads import once

INVITE_LIFETIME = timedelta(days=7)

AccessAction = Literal[
    "owner_grant",
    "grant_access",
    "invite_access",
    "accept_invite",
    "revoke_grant",
    "revoke_invite",
    "access_seen",
    "change_role",
]
RevokeGrantResult = Literal["revoked", "own_grant", "missing"]


class AccessCommand(Contract):
    """The ledger record of one access change."""

    action: AccessAction
    grant_id: UUID | None = None
    invite_id: UUID | None = None
    email: str | None = None
    expires_at: datetime | None = None
    business_role: BusinessRole | None = None
    membership_version: int | None = None


@dataclass(frozen=True)
class GrantedSpace:
    """One Business a person may enter, through one live grant of theirs."""

    space_id: str
    name: str
    grant_id: str
    owner_id: str
    capabilities: tuple[str, ...]

    @property
    def role(self) -> str:
        return legacy_role(self.business_role)

    grantee_id: str = ""
    current_owner_id: str = ""
    business_role: BusinessRole = BusinessRole.EDITOR
    #: The Business's RNC or cédula, from ``spaces``; None until one is saved.
    tax_id: TaxId | None = None

    @property
    def permissions(self) -> frozenset[str]:
        return ROLE_PERMISSIONS[self.business_role]

    def __post_init__(self) -> None:
        object.__setattr__(self, "capabilities", legacy_capabilities(self.business_role))


@dataclass(frozen=True)
class ClosedSpace:
    """A closed Business a person still holds a live grant on: the close paused
    their access; it was not removed. Distinct from a revoked or expired grant,
    which lists nothing."""

    space_id: str
    name: str
    grant_id: str
    role: Literal["owner", "accountant"]
    closed_at: datetime


@dataclass(frozen=True)
class AccessGrant:
    id: str
    grantee_id: str
    email: str | None
    #: The profile name, or None when they set none: the screen shows the email.
    display_name: str | None
    capabilities: tuple[str, ...]
    created_at: datetime
    owner: bool
    #: The grantee dismissed the "you now have access" line (their access_seen
    #: receipt), or is the owner. Until then the Business learns only their name.
    seen: bool = False
    business_role: BusinessRole = BusinessRole.EDITOR


@dataclass(frozen=True)
class AccessInvite:
    id: str
    email: str
    created_at: datetime
    expires_at: datetime
    state: Literal["pending", "expired"] = "pending"
    requested_role: BusinessRole = BusinessRole.EDITOR
    supersedes_id: str | None = None
    resend_wait_seconds: int = 0
    has_account: bool = False
    resend_refusal: ResendRefusal | None = None


@dataclass(frozen=True)
class AccessList:
    grants: tuple[AccessGrant, ...]
    invites: tuple[AccessInvite, ...]

    def has_member(self, email: str) -> bool:
        address = normalize_email(email)
        return any(g.email and g.email.lower() == address for g in self.grants)


class InvalidEmail(ValueError):
    pass


def normalize_email(value: str) -> str:
    """One lowercased address with an ``@`` inside, or ``InvalidEmail``."""

    email = value.strip().lower()
    local, separator, domain = email.partition("@")
    if not separator or not local or not domain or any(c.isspace() for c in email):
        raise InvalidEmail("invalid_email")
    if len(email) > MAX_EMAIL_LENGTH:
        raise InvalidEmail("invalid_email")
    return email


class AccessStore(Protocol):
    def ensure_owner_grant(self, space_id: str, owner_id: str) -> bool:
        """Initialize a Business with no grant history. True when inserted."""
        ...

    def list(self, space_id: str, owner_id: str) -> AccessList: ...

    def give(
        self,
        space_id: str,
        owner_id: str,
        email: str,
        role: BusinessRole = BusinessRole.EDITOR,
        command_key: str | None = None,
    ) -> tuple[bool, AccessList]:
        """Create a pending invitation; exact replay creates nothing."""
        ...

    def resend(self, space_id: str, owner_id: str, invite_id: str) -> AccessList | None:
        """An explicit owner request gives one pending invite a fresh window."""
        ...

    def revoke_grant(
        self, space_id: str, owner_id: str, grant_id: str
    ) -> RevokeGrantResult: ...

    def revoke_invite(self, space_id: str, owner_id: str, invite_id: str) -> bool: ...

    def accept_invites(self, user_id: str) -> int:
        """Legacy read hook; never activates an invitation."""
        ...

    def accept_invite(self, user_id: str, space_id: str, invite_id: str) -> str: ...

    def admits_email(self, email: str) -> bool:
        """Whether a live invitation on an open Business, or a live grant,
        names exactly this email: the Business side of sign-in admission."""
        ...

    def change_role(
        self, space_id: str, actor_id: str, grant_id: str, role: BusinessRole
    ) -> AccessList: ...

    def invitations_for(self, user_id: str) -> tuple[RecipientInvitation, ...]: ...

    def invitation_command(
        self, space_id: str, actor_id: str, command_key: str
    ) -> InvitationCommandResult | None: ...

    def deliver_invitation(
        self,
        space_id: str,
        actor_id: str,
        invite_id: str,
        prepare_send: Callable[[Connection | None, int], Callable[[], DeliveryState]],
        resend: bool = False,
    ) -> DeliveryState: ...

    def spaces_for(self, person_id: str) -> tuple[GrantedSpace, ...]:
        """Every open Business where this person holds a live read grant, their
        own first; the name comes from the space, never from the client."""
        ...

    def capabilities(self, space_id: str, grantee_id: str) -> tuple[str, ...]:
        """What this person's live grant on the space allows, or nothing."""
        ...

    def granted(self, person_id: str, grant_id: str) -> GrantedSpace | None:
        """One live grant of this person, by id, or None: a grant that is not
        theirs, revoked or expired answers the same None."""
        ...

    def closed_spaces_for(self, person_id: str) -> tuple[ClosedSpace, ...]:
        """Every closed Business where this person's grant is otherwise live."""
        ...

    def closed_grant(self, person_id: str, grant_id: str) -> ClosedSpace | None:
        """This person's grant, by id, when only the close keeps it from being live."""
        ...

    def seen_grants(self, person_id: str) -> frozenset[str]:
        """Grants whose one-time "you now have access" line this person dismissed."""
        ...

    def mark_seen(self, person_id: str, grant_id: str) -> None:
        """Record the dismissal once, as this person's own ledger row."""
        ...


def _closed(row: tuple, person_id: str) -> ClosedSpace:
    grant, space, name, _, _, current_owner, closed_at, business_role, *_ = row
    role = legacy_role(BusinessRole(business_role))
    return ClosedSpace(space, name, grant, role, closed_at)


def _granted(row: tuple, person_id: str) -> GrantedSpace:
    grant, space, name, owner, caps, current_owner, _, role, kind, number = row
    return GrantedSpace(
        space,
        name,
        grant,
        owner,
        tuple(caps),
        person_id,
        current_owner,
        BusinessRole(role),
        None if number is None else TaxId(type=kind, value=number),
    )


def _lock(connection: Connection, space_id: str) -> None:
    connection.execute(
        "select id from public.spaces where id=%s for update",
        (space_id,),
    )


def _record(
    connection: Connection,
    *,
    space_id: str,
    actor_id: str,
    grant_id: str,
    issuer_id: str,
    command: AccessCommand,
) -> None:
    """One ledger row per change; the key makes a repeat a no-op."""

    actor = ActorProvenance(
        actor_id=UUID(actor_id),
        actor_kind="member",
        grant_id=UUID(grant_id),
        issuer_id=UUID(issuer_id),
    )
    subject = command.invite_id or command.grant_id
    if command.membership_version is not None:
        subject = f"{subject}:{command.membership_version}"
    if command.expires_at is not None:
        subject = f"{subject}:{command.expires_at.timestamp():.6f}"
    connection.execute(
        "insert into public.business_action_receipts"
        " (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
        (
            space_id,
            actor_id,
            Jsonb(actor.model_dump(mode="json")),
            f"access:{command.action}:{subject}",
            canonical_input_hash(command),
            Jsonb(command.model_dump(mode="json", exclude_none=True)),
            Jsonb({"outcome": "applied"}),
        ),
    )


def _live_grant(connection: Connection, space_id: str, grantee_id: str) -> str | None:
    row = connection.execute(
        "select id::text from public.business_client_grants"
        " where space_id=%s and grantee_id=%s and revoked_at is null"
        " and (expires_at is null or expires_at > now())"
        " order by created_at limit 1",
        (space_id, grantee_id),
    ).fetchone()
    return row[0] if row else None


def _owner_grant_id(connection: Connection, space_id: str, owner_id: str) -> str:
    grant = _live_grant(connection, space_id, owner_id)
    if grant is None:
        grant = ensure_owner_grant(connection, space_id, owner_id) or ""
    if not grant:  # pragma: no cover - the owner lost the space meanwhile
        raise LookupError("business_space_missing")
    return grant


def ensure_owner_grant(
    connection: Connection, space_id: str, owner_id: str
) -> str | None:
    """Initialize the default Owner only when the Business has no grant history."""

    _lock(connection, space_id)
    row = connection.execute(
        "insert into public.business_client_grants (space_id, grantee_id, issuer_id, business_role, capabilities)"
        " select s.id, s.current_owner_id, s.current_owner_id, 'owner', %s::text[] from public.spaces s"
        " where s.id=%s and s.current_owner_id=%s and s.kind='business' and s.closed_at is null"
        " and not exists (select 1 from public.business_client_grants g"
        "   where g.space_id=s.id)"
        " returning id::text",
        (list(legacy_capabilities(BusinessRole.OWNER)), space_id, owner_id),
    ).fetchone()
    if row is None:
        return None
    _record(
        connection,
        space_id=space_id,
        actor_id=owner_id,
        grant_id=row[0],
        issuer_id=owner_id,
        command=AccessCommand(action="owner_grant", grant_id=UUID(row[0])),
    )
    return row[0]


def live_access_grants(
    connection: Connection,
    space_id: str,
    viewer_id: str,
    person_ids: list[str] | None = None,
) -> tuple[AccessGrant, ...]:
    """Live grants and their acknowledgment for a viewer authorized on this Business.

    Shared by Acceso and Actividad; Actividad restricts this to the page's actors.
    """
    with connection.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select g.id::text, g.grantee_id::text, u.email, p.display_name,"
            " g.capabilities, g.created_at, g.business_role, g.grantee_id = %s::uuid or exists("
            "  select 1 from public.business_action_receipts r"
            "  where r.actor_id=g.grantee_id and r.turn_key is null"
            "  and r.command->>'action'='access_seen' and r.command->>'grant_id'=g.id::text"
            " ) as seen from public.business_client_grants g"
            " join auth.users u on u.id=g.grantee_id"
            " left join public.profiles p on p.id=g.grantee_id"
            " where g.space_id=%s and g.revoked_at is null"
            " and (g.expires_at is null or g.expires_at > now())"
            " and (%s::uuid[] is null or g.grantee_id = any(%s::uuid[]))"
            " order by (g.grantee_id = %s::uuid) desc, g.created_at, g.id",
            (viewer_id, space_id, person_ids, person_ids, viewer_id),
        ).fetchall()

    return tuple(
        AccessGrant(
            row["id"],
            row["grantee_id"],
            row["email"],
            profile_name(row["display_name"]),
            tuple(row["capabilities"]),
            row["created_at"],
            row["business_role"] == "owner",
            row["seen"],
            BusinessRole(row["business_role"]),
        )
        for row in rows
    )


def seen_access_person_ids(grants: Iterable[AccessGrant]) -> list[str]:
    """The people whose pictures this Business viewer can read."""
    return sorted({grant.grantee_id for grant in grants if grant.seen})


class PostgresAccessStore(PostgresMembershipCommands):
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def ensure_owner_grant(self, space_id: str, owner_id: str) -> bool:
        with self.pool.connection() as connection, connection.transaction():
            return ensure_owner_grant(connection, space_id, owner_id) is not None

    def _owned(self, connection: Connection, space_id: str, owner_id: str) -> bool:
        from argus.domain.business.memberships import require_manager

        try:
            require_manager(connection, space_id, owner_id)
            return True
        except MembershipError:
            return False

    def _list(self, connection: Connection, space_id: str, owner_id: str) -> AccessList:
        limits = InviteSendLimits()
        grants = live_access_grants(connection, space_id, owner_id)
        with connection.cursor(row_factory=dict_row) as cursor:
            invites = cursor.execute(
                "with snapshot as (select clock_timestamp() as now),"
                " daily as (select count(*) as total from argus_private.business_invite_sends"
                " cross join snapshot where space_id=%s and resend and sent_at>snapshot.now-%s)"
                " select i.id::text, i.email, i.created_at, i.expires_at, i.requested_role, i.supersedes_id::text,"
                f" case when {LIVE_INVITE} then 'pending' else 'expired' end as state,"
                " sends.total as sends, sends.last_sent_at, daily.total as resends_today, snapshot.now,"
                " exists(select 1 from auth.users where lower(email)=i.email) as has_account"
                " from public.business_access_invites i cross join snapshot cross join daily"
                " cross join lateral (select count(*) as total, max(sent_at) as last_sent_at"
                " from argus_private.business_invite_sends where invite_id=i.id) sends"
                " where i.space_id=%s and i.revoked_at is null and i.accepted_at is null"
                " order by i.created_at, i.id",
                (space_id, DAILY_WINDOW, space_id),
            ).fetchall()
        return AccessList(
            grants,
            tuple(
                AccessInvite(
                    row["id"],
                    row["email"],
                    row["created_at"],
                    row["expires_at"],
                    row["state"],
                    BusinessRole(row["requested_role"]),
                    row["supersedes_id"],
                    wait,
                    row["has_account"],
                    code,
                )
                for row in invites
                for code, wait in (
                    resend_refusal(
                        invite_sends=row["sends"],
                        last_sent_at=row["last_sent_at"],
                        business_resends_today=row["resends_today"],
                        now=row["now"],
                        limits=limits,
                    )
                    or (None, 0),
                )
            ),
        )

    def list(self, space_id: str, owner_id: str) -> AccessList:
        with self.pool.connection() as connection:
            if not self._owned(connection, space_id, owner_id):
                raise LookupError("business_space_missing")
            return self._list(connection, space_id, owner_id)

    # Live means: not revoked or expired, the Business open, the person not
    # anonymous, and the issuer still holding owner access: an issuer whose own
    # owner grant was revoked, with no live one since, ends every grant they gave.
    # A closed Business pauses every grant on it; the same grant reads as
    # closed, not removed, until the Business reopens or is purged.
    _LIVE_GRANTS = (
        "select g.id::text, g.space_id::text, s.name, s.created_by::text, g.capabilities, s.current_owner_id::text, s.closed_at, g.business_role,"
        " s.business_tax_id_type, s.business_rnc"
        " from public.business_client_grants g join public.spaces s on s.id=g.space_id"
        " join auth.users u on u.id=g.grantee_id"
        " where g.grantee_id=%s and g.revoked_at is null"
        " and (g.expires_at is null or g.expires_at > clock_timestamp())"
        " and 'read'=any(g.capabilities) and s.kind='business' and s.closed_at {state}"
        " and coalesce(u.is_anonymous,false)=false"
    )
    _GRANTED = _LIVE_GRANTS.format(state="is null")
    _CLOSED = _LIVE_GRANTS.format(state="is not null")

    def capabilities(self, space_id: str, grantee_id: str) -> tuple[str, ...]:
        from argus.domain.business.authority import ActionError, authorize
        from argus.domain.business.contracts.authority import TrustedActor

        actor = TrustedActor(
            actor_id=UUID(grantee_id), actor_kind="member", space_id=UUID(space_id)
        )
        with self.pool.connection() as connection, connection.transaction():
            try:
                return tuple(sorted(authorize(connection, actor).capabilities))
            except ActionError:
                return ()

    def spaces_for(self, person_id: str) -> tuple[GrantedSpace, ...]:
        """The Businesses the person holds a live grant on, read once in a
        request that only reads."""

        return once(("spaces_for", person_id), lambda: self._spaces_for(person_id))

    def _spaces_for(self, person_id: str) -> tuple[GrantedSpace, ...]:
        with self.pool.connection() as connection:
            rows = connection.execute(
                self._GRANTED
                + " order by (s.current_owner_id=%s::uuid and s.business_legacy_default) desc, s.name, g.created_at",
                (person_id, person_id),
            ).fetchall()
        return tuple(_granted(row, person_id) for row in rows)

    def granted(self, person_id: str, grant_id: str) -> GrantedSpace | None:
        with self.pool.connection() as connection:
            row = connection.execute(
                self._GRANTED + " and g.id=%s", (person_id, grant_id)
            ).fetchone()
        return None if row is None else _granted(row, person_id)

    def closed_spaces_for(self, person_id: str) -> tuple[ClosedSpace, ...]:
        with self.pool.connection() as connection:
            rows = connection.execute(
                self._CLOSED + " order by s.closed_at desc, s.id, g.created_at",
                (person_id,),
            ).fetchall()
        return tuple(_closed(row, person_id) for row in rows)

    def closed_grant(self, person_id: str, grant_id: str) -> ClosedSpace | None:
        with self.pool.connection() as connection:
            row = connection.execute(
                self._CLOSED + " and g.id=%s", (person_id, grant_id)
            ).fetchone()
        return _closed(row, person_id) if row else None

    def seen_grants(self, person_id: str) -> frozenset[str]:
        with self.pool.connection() as connection:
            rows = connection.execute(
                "select command->>'grant_id' from public.business_action_receipts"
                " where actor_id=%s and turn_key is null and command->>'action'='access_seen'",
                (person_id,),
            ).fetchall()
        return frozenset(row[0] for row in rows if row[0])

    def mark_seen(self, person_id: str, grant_id: str) -> None:
        found = self.granted(person_id, grant_id)
        if found is None or found.role == "owner":
            # Not this person's live grant, or their own Business: nothing to dismiss.
            return
        from argus.domain.business.authority import authorize
        from argus.domain.business.contracts.authority import TrustedActor

        with self.pool.connection() as connection, connection.transaction():
            auth = authorize(
                connection,
                TrustedActor(
                    actor_id=UUID(person_id),
                    actor_kind="member",
                    space_id=UUID(found.space_id),
                ),
                UUID(grant_id),
            )
            command = AccessCommand(action="access_seen", grant_id=UUID(grant_id))
            connection.execute(
                "insert into public.business_action_receipts"
                " (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome)"
                " values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
                (
                    found.space_id,
                    person_id,
                    Jsonb(auth.provenance.model_dump(mode="json")),
                    f"access:seen:{grant_id}",
                    canonical_input_hash(command),
                    Jsonb(command.model_dump(mode="json", exclude_none=True)),
                    Jsonb({"outcome": "applied"}),
                ),
            )


class InMemoryAccessStore:
    """The same rules without Postgres: the local app and the offline suite.

    Accounts are the emails the test registers through ``confirm``, and closed
    Businesses the ids it closes through ``close``; neither happens on its own.
    """

    def __init__(self, notifications: InMemoryNotificationStore | None = None) -> None:
        self.notifications = notifications or InMemoryNotificationStore()
        self._lock = threading.RLock()
        self._grants: list[dict] = []
        self._invites: list[dict] = []
        self._accounts: dict[str, str] = {}
        self._closed: dict[str, datetime] = {}
        self.ledger: list[AccessCommand] = []
        self._sends: list[dict] = []
        self._commands: dict[tuple[str, str, str], tuple[str, BusinessRole]] = {}
        self._command_invites: dict[tuple[str, str, str], str | None] = {}

    def owner_ids(self, space_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(
                g["grantee_id"] for g in self._grants
                if g["space_id"] == space_id and g["revoked_at"] is None
                and g["business_role"] == BusinessRole.OWNER
            )

    def confirm(self, user_id: str, email: str) -> None:
        with self._lock:
            self._accounts[normalize_email(email)] = user_id

    def close(self, space_id: str) -> None:
        with self._lock:
            self._closed.setdefault(space_id, self._now())

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _invite_alive(self, invite: dict) -> bool:
        """The memory twin of ``LIVE_INVITE``; one test table runs every case on both."""

        if (
            invite["accepted_at"] is not None
            or invite["revoked_at"] is not None
            or invite["expires_at"] <= self._now()
            or invite["space_id"] in self._closed
        ):
            return False
        issuer = self._live(invite["space_id"], invite["issuer_id"])
        required = (
            "assign_owner" if invite["requested_role"] == BusinessRole.OWNER else "manage"
        )
        return issuer is not None and required in ROLE_PERMISSIONS[issuer["business_role"]]

    def _live(self, space_id: str, grantee_id: str) -> dict | None:
        return next(
            (
                g
                for g in self._grants
                if g["space_id"] == space_id
                and g["grantee_id"] == grantee_id
                and g["revoked_at"] is None
            ),
            None,
        )

    def _insert_grant(
        self,
        space_id: str,
        grantee_id: str,
        issuer_id: str,
        role: BusinessRole = BusinessRole.EDITOR,
    ) -> dict:
        grant = {
            "id": str(uuid4()),
            "space_id": space_id,
            "grantee_id": grantee_id,
            "issuer_id": issuer_id,
            "capabilities": legacy_capabilities(role),
            "business_role": role,
            "membership_version": 0,
            "created_at": self._now(),
            "revoked_at": None,
        }
        self._grants.append(grant)
        return grant

    def ensure_owner_grant(self, space_id: str, owner_id: str) -> bool:
        with self._lock:
            if any(g["space_id"] == space_id for g in self._grants):
                return False
            grant = self._insert_grant(space_id, owner_id, owner_id, BusinessRole.OWNER)
            self.ledger.append(
                AccessCommand(action="owner_grant", grant_id=UUID(grant["id"]))
            )
            return True

    def capabilities(self, space_id: str, grantee_id: str) -> tuple[str, ...]:
        with self._lock:
            grant = self._live(space_id, grantee_id)
            return legacy_capabilities(grant["business_role"]) if grant else ()

    def _granted(self, grant: dict) -> GrantedSpace:
        return GrantedSpace(
            grant["space_id"],
            "",
            grant["id"],
            next(
                g["grantee_id"]
                for g in self._grants
                if g["space_id"] == grant["space_id"]
            ),
            legacy_capabilities(grant["business_role"]),
            grant["grantee_id"],
            grant["issuer_id"],
            grant["business_role"],
        )

    def _live_grants(self, person_id: str, *, closed: bool) -> list[dict]:
        with self._lock:
            return [
                g
                for g in self._grants
                if g["grantee_id"] == person_id
                and g["revoked_at"] is None
                and "read" in ROLE_PERMISSIONS[g["business_role"]]
                and (g["space_id"] in self._closed) is closed
            ]

    def _closed_space(self, grant: dict) -> ClosedSpace:
        return ClosedSpace(
            grant["space_id"],
            "",
            grant["id"],
            legacy_role(grant["business_role"]),
            self._closed[grant["space_id"]],
        )

    def spaces_for(self, person_id: str) -> tuple[GrantedSpace, ...]:
        rows = self._live_grants(person_id, closed=False)
        rows.sort(key=lambda g: (g["issuer_id"] != g["grantee_id"], g["created_at"]))
        return tuple(self._granted(g) for g in rows)

    def granted(self, person_id: str, grant_id: str) -> GrantedSpace | None:
        live = self._live_grants(person_id, closed=False)
        grant = next((g for g in live if g["id"] == grant_id), None)
        return self._granted(grant) if grant else None

    def closed_spaces_for(self, person_id: str) -> tuple[ClosedSpace, ...]:
        closed = self._live_grants(person_id, closed=True)
        return tuple(self._closed_space(g) for g in closed)

    def closed_grant(self, person_id: str, grant_id: str) -> ClosedSpace | None:
        closed = self._live_grants(person_id, closed=True)
        grant = next((g for g in closed if g["id"] == grant_id), None)
        return self._closed_space(grant) if grant else None

    def seen_grants(self, person_id: str) -> frozenset[str]:
        with self._lock:
            return frozenset(
                str(c.grant_id)
                for c in self.ledger
                if c.action == "access_seen" and c.email == person_id
            )

    def mark_seen(self, person_id: str, grant_id: str) -> None:
        found = self.granted(person_id, grant_id)
        if found is None or found.role == "owner":
            return
        with self._lock:
            if any(
                c.action == "access_seen" and str(c.grant_id) == grant_id
                for c in self.ledger
            ):
                return
            # The in-memory ledger has no actor column: the person rides in ``email``.
            self.ledger.append(
                AccessCommand(
                    action="access_seen", grant_id=UUID(grant_id), email=person_id
                )
            )

    def _list(self, space_id: str, owner_id: str) -> AccessList:
        now, limits = self._now(), InviteSendLimits()
        resends_today = self._resends_today(space_id, now)
        emails = {user: email for email, user in self._accounts.items()}
        grants = sorted(
            (
                g
                for g in self._grants
                if g["space_id"] == space_id and g["revoked_at"] is None
            ),
            key=lambda g: (g["grantee_id"] != owner_id, g["created_at"]),
        )
        invites = [
            i
            for i in self._invites
            if i["space_id"] == space_id
            and i["revoked_at"] is None
            and i["accepted_at"] is None
        ]
        return AccessList(
            tuple(
                AccessGrant(
                    g["id"],
                    g["grantee_id"],
                    emails.get(g["grantee_id"]),
                    None,
                    legacy_capabilities(g["business_role"]),
                    g["created_at"],
                    g["business_role"] == BusinessRole.OWNER,
                    g["grantee_id"] == owner_id
                    or any(
                        c.action == "access_seen" and str(c.grant_id) == g["id"]
                        for c in self.ledger
                    ),
                    g["business_role"],
                )
                for g in grants
            ),
            tuple(
                AccessInvite(
                    i["id"],
                    i["email"],
                    i["created_at"],
                    i["expires_at"],
                    "pending" if self._invite_alive(i) else "expired",
                    i["requested_role"],
                    i.get("supersedes_id"),
                    wait,
                    i["email"] in self._accounts,
                    code,
                )
                for i in invites
                for sent in ([s["sent_at"] for s in self._sends if s["invite_id"] == i["id"]],)
                for code, wait in (
                    resend_refusal(
                        invite_sends=len(sent),
                        last_sent_at=max(sent, default=None),
                        business_resends_today=resends_today,
                        now=now,
                        limits=limits,
                    ) or (None, 0),
                )
            ),
        )

    def list(self, space_id: str, owner_id: str) -> AccessList:
        with self._lock:
            self._manager(space_id, owner_id)
            return self._list(space_id, owner_id)

    def _manager(
        self, space_id: str, actor_id: str, role: BusinessRole | None = None
    ) -> dict:
        grant = self._live(space_id, actor_id)
        required = "assign_owner" if role == BusinessRole.OWNER else "manage"
        if grant is None or required not in ROLE_PERMISSIONS[grant["business_role"]]:
            raise MembershipError("business_permission_denied")
        return grant

    def give(
        self,
        space_id: str,
        owner_id: str,
        email: str,
        role: BusinessRole = BusinessRole.EDITOR,
        command_key: str | None = None,
    ) -> tuple[bool, AccessList]:
        role, email = BusinessRole(role), normalize_email(email)
        if command_key is not None and (
            not command_key.strip() or len(command_key) > 200
        ):
            raise MembershipError("invalid_idempotency_key")
        with self._lock:
            self._manager(space_id, owner_id, role)
            identity = (space_id, owner_id, command_key)
            if command_key and identity in self._commands:
                if self._commands[identity] != (email, role):
                    raise MembershipError("idempotency_conflict")
                return False, self._list(space_id, owner_id)
            account = self._accounts.get(email)
            if account and self._live(space_id, account):
                if command_key:
                    self._commands[identity] = (email, role)
                    self._command_invites[identity] = None
                return False, self._list(space_id, owner_id)
            pending = next(
                (
                    i
                    for i in self._invites
                    if i["space_id"] == space_id
                    and i["email"] == email
                    and i["revoked_at"] is None
                    and i["accepted_at"] is None
                ),
                None,
            )
            if pending and self._invite_alive(pending):
                if pending["requested_role"] != role:
                    raise MembershipError("business_invite_role_conflict")
                if command_key:
                    self._commands[identity] = (email, role)
                    self._command_invites[identity] = pending["id"]
                return False, self._list(space_id, owner_id)
            if pending:
                pending["revoked_at"] = self._now()
            created_at = self._now()
            invite = {
                "id": str(uuid4()),
                "space_id": space_id,
                "issuer_id": owner_id,
                "email": email,
                "requested_role": role,
                "recipient_id": account,
                "created_at": created_at,
                "expires_at": created_at + INVITE_LIFETIME,
                "accepted_at": None,
                "accepted_grant_id": None,
                "target_grant_id": None,
                "target_version": None,
                "revoked_at": None,
            }
            self._invites.append(invite)
            if command_key:
                self._commands[identity] = (email, role)
                self._command_invites[identity] = invite["id"]
            self.ledger.append(
                AccessCommand(
                    action="invite_access",
                    invite_id=UUID(invite["id"]),
                    email=email,
                    expires_at=invite["expires_at"],
                )
            )
            return True, self._list(space_id, owner_id)

    def resend(self, space_id: str, owner_id: str, invite_id: str) -> AccessList | None:
        with self._lock:
            self._manager(space_id, owner_id)
            replacement = next(
                (
                    i
                    for i in self._invites
                    if i.get("supersedes_id") == invite_id
                    and i["space_id"] == space_id
                    and self._invite_alive(i)
                ),
                None,
            )
            if replacement:
                self._manager(space_id, owner_id, replacement["requested_role"])
                return self._list(space_id, owner_id)
            invite = next(
                (
                    i
                    for i in self._invites
                    if i["space_id"] == space_id
                    and i["id"] == invite_id
                    and i["revoked_at"] is None
                    and i["accepted_at"] is None
                ),
                None,
            )
            if invite is None:
                return None
            self._manager(space_id, owner_id, invite["requested_role"])
            if not self._invite_alive(invite):
                account = self._accounts.get(invite["email"])
                if invite.get("target_grant_id") or (account and self._live(space_id, account)):
                    raise MembershipError("business_invite_membership_changed")
                created_at = self._now()
                invite["revoked_at"] = created_at
                replacement = dict(
                    invite,
                    id=str(uuid4()),
                    issuer_id=owner_id,
                    created_at=created_at,
                    expires_at=created_at + INVITE_LIFETIME,
                    revoked_at=None,
                    supersedes_id=invite_id,
                    delivery_state="pending",
                )
                replacement.pop("command_key", None)
                self._invites.append(replacement)
            return self._list(space_id, owner_id)

    def revoke_grant(
        self, space_id: str, owner_id: str, grant_id: str
    ) -> RevokeGrantResult:
        with self._lock:
            self._manager(space_id, owner_id)
            grant = next(
                (
                    g
                    for g in self._grants
                    if g["id"] == grant_id
                    and g["space_id"] == space_id
                    and g["revoked_at"] is None
                ),
                None,
            )
            if grant is None:
                return "missing"
            if grant["grantee_id"] == owner_id:
                return "own_grant"
            self._manager(space_id, owner_id, grant["business_role"])
            grant["revoked_at"] = self._now()
            grant["membership_version"] += 1
            self.ledger.append(
                AccessCommand(action="revoke_grant", grant_id=UUID(grant_id))
            )
            return "revoked"

    def change_role(
        self, space_id: str, actor_id: str, grant_id: str, role: BusinessRole
    ) -> AccessList:
        role = BusinessRole(role)
        with self._lock:
            self._manager(space_id, actor_id)
            grant = next(
                (
                    g
                    for g in self._grants
                    if g["id"] == grant_id
                    and g["space_id"] == space_id
                    and g["revoked_at"] is None
                ),
                None,
            )
            if grant is None:
                raise MembershipError("business_access_not_found")
            if grant["grantee_id"] == actor_id:
                raise MembershipError("business_self_role_change_forbidden")
            self._manager(space_id, actor_id, grant["business_role"])
            if grant["business_role"] == role:
                return self._list(space_id, actor_id)
            grant["membership_version"] += 1
            self.ledger.append(
                AccessCommand(
                    action="change_role",
                    grant_id=UUID(grant_id),
                    business_role=role,
                    membership_version=grant["membership_version"],
                )
            )
            grant["business_role"], grant["capabilities"] = (
                role,
                legacy_capabilities(role),
            )
            return self._list(space_id, actor_id)

    def revoke_invite(self, space_id: str, owner_id: str, invite_id: str) -> bool:
        with self._lock:
            self._manager(space_id, owner_id)
            invite = next(
                (
                    i
                    for i in self._invites
                    if i["id"] == invite_id
                    and i["space_id"] == space_id
                    and i["revoked_at"] is None
                    and i["accepted_at"] is None
                ),
                None,
            )
            if invite is None:
                return False
            self._manager(space_id, owner_id, invite["requested_role"])
            invite["revoked_at"] = self._now()
            self.ledger.append(
                AccessCommand(
                    action="revoke_invite",
                    invite_id=UUID(invite_id),
                    email=invite["email"],
                )
            )
            return True

    def accept_invites(self, user_id: str) -> int:
        return 0

    def accept_invite(self, user_id: str, space_id: str, invite_id: str) -> str:
        with self._lock:
            email = next((e for e, u in self._accounts.items() if u == user_id), None)
            invite = next(
                (
                    i
                    for i in self._invites
                    if i["id"] == invite_id
                    and i["space_id"] == space_id
                    and i["email"] == email
                    and i.get("recipient_id") in (None, user_id)
                ),
                None,
            )
            if invite is None:
                raise MembershipError("business_invite_not_available")
            if invite["accepted_at"] is not None:
                grant = self._live(space_id, user_id)
                if grant is None or grant["id"] != invite["accepted_grant_id"]:
                    raise MembershipError("business_grant_not_live")
                return grant["id"]
            if not self._invite_alive(invite):
                raise MembershipError("business_invite_not_available")
            live = self._live(space_id, user_id)
            if invite.get("target_grant_id"):
                if (
                    live is None
                    or live["id"] != invite["target_grant_id"]
                    or live["membership_version"] != invite["target_version"]
                ):
                    raise MembershipError("business_invite_membership_changed")
                grant = live
                grant["business_role"] = invite["requested_role"]
                grant["capabilities"] = legacy_capabilities(invite["requested_role"])
                grant["membership_version"] += 1
            else:
                if live:
                    raise MembershipError("business_membership_already_active")
                grant = self._insert_grant(
                    space_id, user_id, invite["issuer_id"], invite["requested_role"]
                )
            invite["accepted_at"], invite["accepted_grant_id"] = self._now(), grant["id"]
            self.ledger.append(
                AccessCommand(
                    action="accept_invite",
                    invite_id=UUID(invite_id),
                    grant_id=UUID(grant["id"]),
                    email=email,
                )
            )
            return grant["id"]

    def admits_email(self, email: str) -> bool:
        try:
            email = normalize_email(email)
        except InvalidEmail:
            return False
        with self._lock:
            if any(i["email"] == email and self._invite_alive(i) for i in self._invites):
                return True
            person = self._accounts.get(email)
            return person is not None and any(
                g["grantee_id"] == person and g["revoked_at"] is None
                for g in self._grants
            )

    def invitations_for(self, user_id: str) -> tuple[RecipientInvitation, ...]:
        with self._lock:
            email = next((e for e, u in self._accounts.items() if u == user_id), None)
            return tuple(
                {
                    "id": i["id"],
                    "space_id": i["space_id"],
                    "name": "",
                    "requested_role": i["requested_role"],
                    "expires_at": i["expires_at"],
                }
                for i in self._invites
                if i["email"] == email
                and i.get("recipient_id") in (None, user_id)
                and self._invite_alive(i)
            )

    def _resends_today(self, space_id: str, now: datetime) -> int:
        return sum(
            s["space_id"] == space_id and s["resend"] and s["sent_at"] > now - DAILY_WINDOW
            for s in self._sends
        )

    def deliver_invitation(
        self,
        space_id: str,
        actor_id: str,
        invite_id: str,
        prepare_send: Callable[[Connection | None, int], Callable[[], DeliveryState]],
        resend: bool = False,
    ) -> DeliveryState:
        with self._lock:
            self._manager(space_id, actor_id)
            invite = next(
                (
                    i
                    for i in self._invites
                    if i["id"] == invite_id
                    and i["space_id"] == space_id
                    and self._invite_alive(i)
                ),
                None,
            )
            if invite is None:
                raise MembershipError("business_invite_not_available")
            self._manager(space_id, actor_id, invite["requested_role"])
            now = self._now()
            sent = [s["sent_at"] for s in self._sends if s["invite_id"] == invite_id]
            if resend:
                refused = resend_refusal(
                    invite_sends=len(sent),
                    last_sent_at=max(sent, default=None),
                    business_resends_today=self._resends_today(space_id, now),
                    now=now,
                    limits=InviteSendLimits(),
                )
                if refused:
                    raise InviteSendRefused(*refused)
            elif invite.get("delivery_state") == "accepted":
                return "accepted"
            elif invite.get("delivery_state") in ("sending", "uncertain"):
                return "uncertain"
            send = prepare_send(None, len(sent) + 1)
            reservation = {
                "invite_id": invite_id, "space_id": space_id, "resend": resend, "sent_at": now
            }
            self._sends.append(reservation)
            invite["delivery_state"] = "sending"
        try:
            status = send()
        except Exception:
            status = "uncertain"
        with self._lock:
            latest = next(
                (s for s in reversed(self._sends) if s["invite_id"] == invite_id), None
            )
            if (
                latest is reservation
                and invite["accepted_at"] is None
                and invite["revoked_at"] is None
            ):
                invite["delivery_state"] = status
        return status

    def invitation_command(
        self, space_id: str, actor_id: str, command_key: str
    ) -> InvitationCommandResult | None:
        with self._lock:
            self._manager(space_id, actor_id)
            value = self._commands.get((space_id, actor_id, command_key))
            if value is None:
                return None
            invite = next(
                (
                    i
                    for i in self._invites
                    if i["id"]
                    == self._command_invites.get((space_id, actor_id, command_key))
                ),
                None,
            )
            if invite is None:
                return {"invite_id": None, "state": "already_member", "delivery": None}
            state = (
                "accepted"
                if invite["accepted_at"]
                else "revoked"
                if invite["revoked_at"]
                else "pending"
                if self._invite_alive(invite)
                else "expired"
            )
            return {
                "invite_id": invite["id"],
                "state": state,
                "delivery": "uncertain"
                if invite.get("delivery_state") == "sending"
                else invite.get("delivery_state", "pending"),
            }
