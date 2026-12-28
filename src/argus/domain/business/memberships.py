"""Transactional membership and invitation commands."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Literal, TypedDict
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from argus.domain.business.invite_landing import InvitationLanding, verifies_landing_code
from argus.domain.business.invite_sends import (
    DAILY_WINDOW,
    SEND_COUNTS,
    SEND_COUNTS_JOINS,
    SEND_COUNTS_WITH,
    InviteSendCounts,
    InviteSendLimits,
    send_refusal,
)
from argus.domain.business.people import profile_name
from argus.domain.business.roles import (
    ROLE_PERMISSIONS,
    BusinessRole,
    legacy_capabilities,
)

if TYPE_CHECKING:
    from argus.domain.business.access import AccessList, RevokeGrantResult

DeliveryState = Literal[
    "accepted", "failed", "not_configured", "pending", "sending", "uncertain"
]


class InvitationCommandResult(TypedDict):
    invite_id: str | None
    state: Literal["already_member", "accepted", "revoked", "pending", "expired"]
    delivery: DeliveryState | None


class RecipientInvitation(TypedDict):
    id: str
    space_id: str
    name: str
    requested_role: BusinessRole
    expires_at: datetime


class MembershipError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class InviteSendRefused(MembershipError):
    def __init__(self, code: str, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code)


def _roles_holding(permission: str) -> str:
    held = (f"'{role.value}'" for role, has in ROLE_PERMISSIONS.items() if permission in has)
    return f"array[{','.join(held)}]::text[]"


# A grant g that works now: its Business s is open and its person u may act.
_ACTIVE_MEMBER = (
    "g.revoked_at is null and (g.expires_at is null or g.expires_at>clock_timestamp())"
    " and s.closed_at is null and s.kind='business' and not coalesce(u.is_anonymous,false)"
    " and (u.banned_until is null or u.banned_until<=clock_timestamp())"
    " and not exists(select 1 from argus_private.account_deletion_runs d where d.user_id=u.id)"
)

# The one rule for "invite i can still be accepted": open, in time, and issued by
# someone who may still grant that role in an open Business. Every reader uses it.
LIVE_INVITE = (
    "(i.accepted_at is null and i.revoked_at is null and i.expires_at>clock_timestamp()"
    " and exists(select 1 from public.business_client_grants g"
    " join public.spaces s on s.id=g.space_id join auth.users u on u.id=g.grantee_id"
    f" where g.space_id=i.space_id and g.grantee_id=i.issuer_id and {_ACTIVE_MEMBER}"
    " and g.business_role=any(case when i.requested_role='owner'"
    f" then {_roles_holding('assign_owner')} else {_roles_holding('manage')} end)))"
)


def admits_email_sql(email_sql: str) -> str:
    """A closed Business keeps admitting its grantees until the purge deletes
    it, so its owner can reopen it and its members see it closed."""

    return (
        "(exists(select 1 from public.business_access_invites i"
        f" where i.email={email_sql} and {LIVE_INVITE})"
        " or exists(select 1 from public.business_client_grants g"
        " join public.spaces s on s.id=g.space_id"
        f" join auth.users grantee on grantee.id=g.grantee_id where lower(grantee.email)={email_sql}"
        " and g.revoked_at is null and (g.expires_at is null or g.expires_at>clock_timestamp())"
        " and s.kind='business'))"
    )


def require_manager(
    connection: Connection, space_id: str, actor_id: str, role: BusinessRole | None = None
) -> str:
    from argus.domain.business.access import _lock

    _lock(connection, space_id)
    row = connection.execute(
        "select g.id::text,g.business_role from public.business_client_grants g"
        " join public.spaces s on s.id=g.space_id join auth.users u on u.id=g.grantee_id"
        f" where g.space_id=%s and g.grantee_id=%s and {_ACTIVE_MEMBER}"
        " order by g.created_at limit 1",
        (space_id, actor_id),
    ).fetchone()
    required = "assign_owner" if role == BusinessRole.OWNER else "manage"
    if row is None or required not in ROLE_PERMISSIONS[BusinessRole(row[1])]:
        raise MembershipError("business_permission_denied")
    return row[0]


def remember_command(
    db: Connection,
    space_id: str,
    actor_id: str,
    command_key: str | None,
    email: str,
    role: BusinessRole,
    invite_id: str | None,
) -> None:
    if command_key:
        db.execute(
            "insert into argus_private.business_invitation_commands(space_id,actor_id,command_key,email,requested_role,invite_id)"
            " values(%s,%s,%s,%s,%s,%s)",
            (space_id, actor_id, command_key, email, role.value, invite_id),
        )


class PostgresMembershipCommands:
    pool: ConnectionPool

    def give(
        self,
        space_id: str,
        owner_id: str,
        email: str,
        role: BusinessRole = BusinessRole.EDITOR,
        command_key: str | None = None,
    ) -> tuple[bool, AccessList]:
        with self.pool.connection() as db, db.transaction():
            return self._give(db, space_id, owner_id, email, role, command_key)

    def _give(
        self,
        db: Connection,
        space_id: str,
        owner_id: str,
        email: str,
        role: BusinessRole = BusinessRole.EDITOR,
        command_key: str | None = None,
    ) -> tuple[bool, AccessList]:
        from argus.domain.business.access import (
            INVITE_LIFETIME,
            AccessCommand,
            _record,
            normalize_email,
        )

        role, email = BusinessRole(role), normalize_email(email)
        if command_key is not None and (
            not command_key.strip() or len(command_key) > 200
        ):
            raise MembershipError("invalid_idempotency_key")
        actor_grant = require_manager(db, space_id, owner_id, role)
        if command_key:
            previous = db.execute(
                "select email,requested_role from argus_private.business_invitation_commands"
                " where space_id=%s and actor_id=%s and command_key=%s",
                (space_id, owner_id, command_key),
            ).fetchone()
            if previous:
                if previous != (email, role.value):
                    raise MembershipError("idempotency_conflict")
                return False, self._list(db, space_id, owner_id)
        if self._has_member(db, space_id, email):
            remember_command(db, space_id, owner_id, command_key, email, role, None)
            return False, self._list(db, space_id, owner_id)
        pending = db.execute(
            f"select i.id::text,i.requested_role,{LIVE_INVITE} from public.business_access_invites i"
            " where i.space_id=%s and i.email=%s and i.revoked_at is null and i.accepted_at is null for update",
            (space_id, email),
        ).fetchone()
        if pending and pending[2]:
            if pending[1] != role.value:
                raise MembershipError("business_invite_role_conflict")
            remember_command(db, space_id, owner_id, command_key, email, role, pending[0])
            return False, self._list(db, space_id, owner_id)
        if pending:
            db.execute(
                "update public.business_access_invites set revoked_at=clock_timestamp() where id=%s",
                (pending[0],),
            )
        invite = db.execute(
            "insert into public.business_access_invites(space_id,issuer_id,email,requested_role,expires_at,recipient_id)"
            " values(%s,%s,%s,%s,clock_timestamp()+%s,(select id from auth.users where lower(email)=%s)) returning id::text,expires_at",
            (
                space_id,
                owner_id,
                email,
                role.value,
                INVITE_LIFETIME,
                email,
            ),
        ).fetchone()
        remember_command(db, space_id, owner_id, command_key, email, role, invite[0])
        _record(
            db,
            space_id=space_id,
            actor_id=owner_id,
            grant_id=actor_grant,
            issuer_id=owner_id,
            command=AccessCommand(
                action="invite_access",
                invite_id=UUID(invite[0]),
                email=email,
                expires_at=invite[1],
            ),
        )
        return True, self._list(db, space_id, owner_id)

    @staticmethod
    def _has_member(db: Connection, space_id: str, email: str) -> bool:
        return db.execute(
            "select 1 from public.business_client_grants g join auth.users u on u.id=g.grantee_id"
            " where g.space_id=%s and lower(u.email)=%s and g.revoked_at is null"
            " and (g.expires_at is null or g.expires_at>clock_timestamp())",
            (space_id, email),
        ).fetchone() is not None

    def resend(self, space_id: str, owner_id: str, invite_id: str) -> AccessList | None:
        from argus.domain.business.access import INVITE_LIFETIME

        with self.pool.connection() as db, db.transaction():
            require_manager(db, space_id, owner_id)
            replacement = db.execute(
                "select i.requested_role from public.business_access_invites i"
                f" where i.supersedes_id=%s and i.space_id=%s and {LIVE_INVITE}",
                (invite_id, space_id),
            ).fetchone()
            if replacement:
                require_manager(db, space_id, owner_id, BusinessRole(replacement[0]))
                return self._list(db, space_id, owner_id)
            row = db.execute(
                f"select i.email,i.requested_role,{LIVE_INVITE},i.target_grant_id"
                " from public.business_access_invites i"
                " where i.id=%s and i.space_id=%s and i.accepted_at is null and i.revoked_at is null for update",
                (invite_id, space_id),
            ).fetchone()
            if row is None:
                return None
            require_manager(db, space_id, owner_id, BusinessRole(row[1]))
            if not row[2]:
                if row[3] is not None or self._has_member(db, space_id, row[0]):
                    raise MembershipError("business_invite_membership_changed")
                db.execute(
                    "update public.business_access_invites set revoked_at=clock_timestamp() where id=%s",
                    (invite_id,),
                )
                replacement = db.execute(
                    "insert into public.business_access_invites(space_id,issuer_id,email,requested_role,expires_at,recipient_id,target_grant_id,target_version,supersedes_id)"
                    " select space_id,%s,email,requested_role,clock_timestamp()+%s,recipient_id,target_grant_id,target_version,id from public.business_access_invites where id=%s returning id::text",
                    (owner_id, INVITE_LIFETIME, invite_id),
                ).fetchone()
            return self._list(db, space_id, owner_id)

    def revoke_grant(
        self, space_id: str, owner_id: str, grant_id: str
    ) -> RevokeGrantResult:
        from argus.domain.business.access import AccessCommand, _record

        with self.pool.connection() as db, db.transaction():
            actor_grant = require_manager(db, space_id, owner_id)
            row = db.execute(
                "select grantee_id::text,business_role from public.business_client_grants"
                " where id=%s and space_id=%s and revoked_at is null for update",
                (grant_id, space_id),
            ).fetchone()
            if row is None:
                return "missing"
            if row[0] == owner_id:
                return "own_grant"
            require_manager(db, space_id, owner_id, BusinessRole(row[1]))
            self._retain_owner(db, space_id, grant_id, row[1])
            db.execute(
                "update public.business_client_grants set revoked_at=clock_timestamp() where id=%s",
                (grant_id,),
            )
            _record(
                db,
                space_id=space_id,
                actor_id=owner_id,
                grant_id=actor_grant,
                issuer_id=owner_id,
                command=AccessCommand(action="revoke_grant", grant_id=UUID(grant_id)),
            )
            return "revoked"

    @staticmethod
    def _retain_owner(
        db: Connection, space_id: str, grant_id: str, current_role: str
    ) -> None:
        if (
            current_role == "owner"
            and not db.execute(
                "select 1 from public.business_client_grants where space_id=%s and id<>%s"
                " and business_role='owner' and revoked_at is null and expires_at is null",
                (space_id, grant_id),
            ).fetchone()
        ):
            raise MembershipError("business_last_owner_required")

    def change_role(
        self, space_id: str, actor_id: str, grant_id: str, role: BusinessRole
    ) -> AccessList:
        from argus.domain.business.access import AccessCommand, _record
        from argus.domain.business.lifecycle import (
            BusinessLifecycleError,
            require_ownership_admission,
        )

        role = BusinessRole(role)
        with self.pool.connection() as db, db.transaction():
            if role == BusinessRole.OWNER:
                # Account deletion locks the person before it checks their Businesses.
                recipient = db.execute(
                    "select u.id from auth.users u join public.business_client_grants g on g.grantee_id=u.id"
                    " where g.id=%s and g.space_id=%s and u.email_confirmed_at is not null"
                    " and not coalesce(u.is_anonymous,false)"
                    " and (u.banned_until is null or u.banned_until<=clock_timestamp()) for no key update of u",
                    (grant_id, space_id),
                ).fetchone()
            actor_grant = require_manager(db, space_id, actor_id)
            row = db.execute(
                "select grantee_id::text,business_role from public.business_client_grants"
                " where id=%s and space_id=%s and revoked_at is null"
                " and (expires_at is null or expires_at>clock_timestamp()) for update",
                (grant_id, space_id),
            ).fetchone()
            if row is None:
                raise MembershipError("business_access_not_found")
            if row[0] == actor_id:
                raise MembershipError("business_self_role_change_forbidden")
            require_manager(db, space_id, actor_id, BusinessRole(row[1]))
            if role != BusinessRole.OWNER:
                self._retain_owner(db, space_id, grant_id, row[1])
            if row[1] == role.value:
                return self._list(db, space_id, actor_id)
            if role == BusinessRole.OWNER:
                if recipient is None:
                    raise MembershipError("business_access_not_found")
                try:
                    require_ownership_admission(db, row[0])
                except BusinessLifecycleError as error:
                    raise MembershipError("business_access_not_found") from error
            version = db.execute(
                "update public.business_client_grants set business_role=%s,"
                " expires_at=case when %s='owner' then null else expires_at end"
                " where id=%s returning membership_version",
                (role.value, role.value, grant_id),
            ).fetchone()[0]
            _record(
                db,
                space_id=space_id,
                actor_id=actor_id,
                grant_id=actor_grant,
                issuer_id=actor_id,
                command=AccessCommand(
                    action="change_role",
                    grant_id=UUID(grant_id),
                    business_role=role,
                    membership_version=version,
                ),
            )
            return self._list(db, space_id, actor_id)

    def revoke_invite(self, space_id: str, owner_id: str, invite_id: str) -> bool:
        from argus.domain.business.access import AccessCommand, _record

        with self.pool.connection() as db, db.transaction():
            actor_grant = require_manager(db, space_id, owner_id)
            row = db.execute(
                "select email,requested_role from public.business_access_invites where id=%s and space_id=%s"
                " and revoked_at is null and accepted_at is null for update",
                (invite_id, space_id),
            ).fetchone()
            if row is None:
                return False
            require_manager(db, space_id, owner_id, BusinessRole(row[1]))
            db.execute(
                "update public.business_access_invites set revoked_at=clock_timestamp() where id=%s",
                (invite_id,),
            )
            _record(
                db,
                space_id=space_id,
                actor_id=owner_id,
                grant_id=actor_grant,
                issuer_id=owner_id,
                command=AccessCommand(
                    action="revoke_invite", invite_id=UUID(invite_id), email=row[0]
                ),
            )
            return True

    def accept_invites(self, user_id: str) -> int:
        return 0

    def accept_invite(self, user_id: str, space_id: str, invite_id: str) -> str:
        from argus.domain.business.access import AccessCommand, _lock, _record
        from argus.domain.business.lifecycle import require_ownership_admission

        with self.pool.connection() as db, db.transaction():
            person = db.execute(
                "select lower(email) from auth.users where id=%s and email_confirmed_at is not null"
                " and not coalesce(is_anonymous,false) and (banned_until is null or banned_until<=clock_timestamp())"
                " for no key update",
                (user_id,),
            ).fetchone()
            if person is None:
                raise MembershipError("business_invite_recipient_required")
            require_ownership_admission(db, user_id)
            _lock(db, space_id)
            row = db.execute(
                "select i.issuer_id::text,i.email,i.requested_role,i.accepted_grant_id::text,i.accepted_at,"
                f" i.revoked_at,{LIVE_INVITE},i.target_grant_id::text,i.target_version from public.business_access_invites i"
                " join public.spaces s on s.id=i.space_id where i.id=%s and i.space_id=%s and i.email=%s"
                " and (i.recipient_id is null or i.recipient_id=%s) and s.kind='business' and s.closed_at is null for update of i",
                (invite_id, space_id, person[0], user_id),
            ).fetchone()
            if row is None:
                raise MembershipError("business_invite_not_available")
            if row[4] is not None:
                live = db.execute(
                    "select id::text from public.business_client_grants where id=%s and grantee_id=%s"
                    " and revoked_at is null and (expires_at is null or expires_at>clock_timestamp())",
                    (row[3], user_id),
                ).fetchone()
                if live is None:
                    raise MembershipError("business_grant_not_live")
                return live[0]
            if row[5] is not None or not row[6]:
                raise MembershipError("business_invite_not_available")
            role = BusinessRole(row[2])
            if row[7] is not None:
                updated = db.execute(
                    "update public.business_client_grants set business_role=%s,expires_at=case when %s='owner' then null else expires_at end where id=%s and space_id=%s and grantee_id=%s"
                    " and membership_version=%s and revoked_at is null and (expires_at is null or expires_at>clock_timestamp()) returning id::text",
                    (role.value, role.value, row[7], space_id, user_id, row[8]),
                ).fetchone()
                if updated is None:
                    raise MembershipError("business_invite_membership_changed")
                grant = updated[0]
            else:
                if db.execute(
                    "select 1 from public.business_client_grants where space_id=%s and grantee_id=%s"
                    " and revoked_at is null and (expires_at is null or expires_at>clock_timestamp())",
                    (space_id, user_id),
                ).fetchone():
                    raise MembershipError("business_membership_already_active")
                grant = db.execute(
                    "insert into public.business_client_grants(space_id,grantee_id,issuer_id,business_role,capabilities)"
                    " values(%s,%s,%s,%s,%s::text[]) returning id::text",
                    (
                        space_id,
                        user_id,
                        row[0],
                        role.value,
                        list(legacy_capabilities(role)),
                    ),
                ).fetchone()[0]
            db.execute(
                "update public.business_access_invites set accepted_at=clock_timestamp(),accepted_grant_id=%s where id=%s",
                (grant, invite_id),
            )
            _record(
                db,
                space_id=space_id,
                actor_id=user_id,
                grant_id=grant,
                issuer_id=row[0],
                command=AccessCommand(
                    action="accept_invite",
                    invite_id=UUID(invite_id),
                    grant_id=UUID(grant),
                    email=row[1],
                ),
            )
            return grant

    def admits_email(self, email: str) -> bool:
        from argus.domain.business.access import InvalidEmail, normalize_email

        try:
            email = normalize_email(email)
        except InvalidEmail:
            return False
        with self.pool.connection() as db:
            return db.execute(
                f"select {admits_email_sql('%(email)s')}", {"email": email}
            ).fetchone()[0]

    def invitation_landing(self, invite_id: str, code: str) -> InvitationLanding | None:
        """At most the live row named by this private read-only credential."""
        with self.pool.connection() as db:
            row = db.execute(
                "select s.name,p.display_name,i.requested_role,i.expires_at"
                " from public.business_access_invites i join public.spaces s on s.id=i.space_id"
                " left join public.profiles p on p.id=i.issuer_id"
                f" where i.id=%s and {LIVE_INVITE}",
                (invite_id,),
            ).fetchone()
        if row is None or not verifies_landing_code(code, invite_id, row[3]):
            return None
        inviter_name = profile_name(row[1])
        if inviter_name is None:
            return None
        return InvitationLanding(
            business_name=row[0],
            inviter_name=inviter_name,
            role=BusinessRole(row[2]),
            state="pending",
            expires_at=row[3],
        )

    def invitations_for(self, user_id: str) -> tuple[RecipientInvitation, ...]:
        with self.pool.connection() as db:
            return tuple(
                RecipientInvitation(
                    id=row[0],
                    space_id=row[1],
                    name=row[2],
                    requested_role=BusinessRole(row[3]),
                    expires_at=row[4],
                )
                for row in db.execute(
                    "select i.id::text,i.space_id::text,s.name,i.requested_role,i.expires_at"
                    " from public.business_access_invites i join public.spaces s on s.id=i.space_id"
                    " join auth.users u on lower(u.email)=i.email where u.id=%s and not coalesce(u.is_anonymous,false)"
                    " and (i.recipient_id is null or i.recipient_id=u.id) and u.email_confirmed_at is not null"
                    f" and {LIVE_INVITE}",
                    (user_id,),
                ).fetchall()
            )

    def deliver_invitation(
        self,
        space_id: str,
        actor_id: str,
        invite_id: str,
        prepare_send: Callable[[Connection | None, int], Callable[[], DeliveryState]],
        resend: bool = False,
    ) -> DeliveryState:
        with self.pool.connection() as db, db.transaction():
            # Locks the Business row, then the invite row below: each count is
            # read and reserved under the row that owns its limit.
            require_manager(db, space_id, actor_id)
            row = db.execute(
                "select i.requested_role,i.delivery_state from public.business_access_invites i"
                f" where i.id=%s and i.space_id=%s and {LIVE_INVITE} for update",
                (invite_id, space_id),
            ).fetchone()
            if row is None:
                raise MembershipError("business_invite_not_available")
            require_manager(db, space_id, actor_id, BusinessRole(row[0]))
            if not resend and row[1] == "accepted":
                return "accepted"
            if not resend and row[1] in ("sending", "uncertain"):
                return "uncertain"
            with db.cursor(row_factory=dict_row) as cursor:
                counts = InviteSendCounts.read(
                    cursor.execute(
                        f"{SEND_COUNTS_WITH}select {SEND_COUNTS}"
                        f" from public.business_access_invites i{SEND_COUNTS_JOINS} where i.id=%(invite_id)s",
                        {"space_id": space_id, "window": DAILY_WINDOW, "invite_id": invite_id},
                    ).fetchone()
                )
            refused = send_refusal(counts, InviteSendLimits(), resend=resend)
            if refused and resend:
                raise InviteSendRefused(*refused)
            if refused:
                # Nothing was tried, so no send is recorded and Reenviar opens on its own.
                db.execute(
                    "update public.business_access_invites set delivery_state='failed' where id=%s",
                    (invite_id,),
                )
                return "failed"
            send = prepare_send(db, counts.invite_sends + 1)
            reservation = db.execute(
                "insert into argus_private.business_invite_sends(invite_id,space_id,resend)"
                " values(%s,%s,%s) returning id",
                (invite_id, space_id, resend),
            ).fetchone()[0]
            db.execute(
                "update public.business_access_invites set delivery_state='sending' where id=%s",
                (invite_id,),
            )
        try:
            status = send()
        except Exception:
            status = "uncertain"
        with self.pool.connection() as db, db.transaction():
            # Lock first, then read the latest send in a fresh statement snapshot.
            pending = db.execute(
                "select id from public.business_access_invites where id=%s"
                " and accepted_at is null and revoked_at is null for update",
                (invite_id,),
            ).fetchone()
            if pending is not None:
                db.execute(
                    "update public.business_access_invites set delivery_state=%s where id=%s"
                    " and %s=(select id from argus_private.business_invite_sends where invite_id=%s"
                    " order by sent_at desc,id desc limit 1)",
                    (status, invite_id, reservation, invite_id),
                )
        return status

    def invitation_command(
        self, space_id: str, actor_id: str, command_key: str
    ) -> InvitationCommandResult | None:
        with self.pool.connection() as db, db.transaction():
            require_manager(db, space_id, actor_id)
            row = db.execute(
                f"select c.invite_id::text,i.accepted_at,i.revoked_at,{LIVE_INVITE},i.delivery_state"
                " from argus_private.business_invitation_commands c left join public.business_access_invites i on i.id=c.invite_id"
                " where c.space_id=%s and c.actor_id=%s and c.command_key=%s",
                (space_id, actor_id, command_key),
            ).fetchone()
            if row is None:
                return None
            state = (
                "already_member"
                if row[0] is None
                else "accepted"
                if row[1]
                else "revoked"
                if row[2]
                else "pending"
                if row[3]
                else "expired"
            )
            return {
                "invite_id": row[0],
                "state": state,
                "delivery": "uncertain" if row[4] == "sending" else row[4],
            }
