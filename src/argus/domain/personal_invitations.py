"""Personal invites never confer admission. Delivery is a committed reservation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from typing import Literal
from uuid import UUID

from psycopg import Connection
from psycopg_pool import ConnectionPool

from argus.domain.business.access import normalize_email
from argus.domain.business.invite_sends import (
    PersonalInviteSendLimits,
    PersonalSendRefusal,
    reserve_personal_send,
)
from argus.domain.resend_email import delivery_outcome

PAGE_SIZE = 20


class Refusal(Enum):
    DUPLICATE = auto()
    SENDER_LIMIT = auto()
    OTHER_LIMIT = auto()
    FAILED = auto()
    UNCERTAIN = auto()


class InvitationRefused(Exception):
    def __init__(self, reason: Refusal) -> None:
        self.reason = reason
        super().__init__(reason.name)


@dataclass(frozen=True)
class InvitationHistory:
    id: str
    email: str
    created_at: datetime
    status: Literal["pending", "joined"]


@dataclass(frozen=True)
class InvitationSnapshot:
    code: str
    sent: int
    joined: int
    history: tuple[InvitationHistory, ...]
    next_cursor: str | None


_SNAPSHOT = """
with mine as materialized (
    select id,recipient_email,delivery_state,reservation_id
    from argus_private.personal_invitations where sender_id=%(sender)s
), credited as materialized (
    select m.recipient_email,m.recipient_user_id
    from argus_private.access_request_mail m
    join mine on mine.id=m.invitation_id
    join public.private_alpha_allowlist a on a.email=m.recipient_email
    join auth.users u on u.id=m.recipient_user_id
    where u.email_confirmed_at is not null and u.created_at>a.created_at
), accepted as materialized (
    select m.id,m.recipient_email as email,r.sent_at
    from mine m join argus_private.business_invite_sends r on r.id=m.reservation_id
    where m.delivery_state='accepted'
), page as (
    select id,email,sent_at,
        case when email in (select recipient_email from credited) then 'joined' else 'pending' end as status
    from accepted
    where %(cursor)s::uuid is null or (sent_at,id)<(select sent_at,id from accepted where id=%(cursor)s)
    order by sent_at desc,id desc limit %(size)s
)
select (select id::text from mine where recipient_email is null),
    (select count(*) from accepted), (select count(distinct recipient_user_id) from credited),
    coalesce((select jsonb_agg(jsonb_build_object('id',id,'email',email,
        'created_at',sent_at,'status',status) order by sent_at desc,id desc) from page),'[]'::jsonb)
"""


def _snapshot(db: Connection, sender_id: str, cursor: UUID | None = None) -> InvitationSnapshot:
    # The null-address row is the sender's one stable link.
    db.execute(
        "insert into argus_private.personal_invitations(sender_id)"
        " values(%s) on conflict(sender_id,recipient_email) do nothing",
        (sender_id,),
    )
    code, sent, joined, history = db.execute(
        _SNAPSHOT, {"sender": sender_id, "cursor": cursor, "size": PAGE_SIZE + 1}
    ).fetchone()
    rows = tuple(
        InvitationHistory(
            id=item["id"], email=item["email"],
            created_at=datetime.fromisoformat(item["created_at"]), status=item["status"],
        )
        for item in history[:PAGE_SIZE]
    )
    return InvitationSnapshot(code, sent, joined, rows, rows[-1].id if len(history) > PAGE_SIZE else None)


class _AcceptedReplay(Exception):
    pass


def _check_command(db: Connection, sender: str, email: str, key: UUID) -> None:
    command, reservation, state = db.execute(
        "select (select id from argus_private.business_invite_sends where personal_command_key=%s),"
        " i.reservation_id,i.delivery_state"
        " from (select 1) seed left join argus_private.personal_invitations i"
        " on i.sender_id=%s and i.recipient_email=%s",
        (key, sender, email),
    ).fetchone()
    if command is not None:
        if command == reservation and state == "accepted":
            raise _AcceptedReplay
        raise InvitationRefused(Refusal.UNCERTAIN)
    if state == "accepted":
        raise InvitationRefused(Refusal.DUPLICATE)
    if state in ("uncertain", "sending"):
        raise InvitationRefused(Refusal.UNCERTAIN)


class PersonalInvitations:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def read(self, sender_id: str, cursor: UUID | None = None) -> InvitationSnapshot:
        with self._pool.connection() as db, db.transaction():
            return _snapshot(db, sender_id, cursor)

    def send(
        self, sender_id: str, recipient: str, command: UUID,
        transport: Callable[[str, str], object],
    ) -> InvitationSnapshot:
        email = normalize_email(recipient)
        try:
            with self._pool.connection() as db, db.transaction():
                reserved = reserve_personal_send(
                    db, sender_id, email, PersonalInviteSendLimits(), command_key=command,
                    before_reserve=lambda: _check_command(db, sender_id, email, command),
                )
                if isinstance(reserved, PersonalSendRefusal):
                    raise InvitationRefused(
                        Refusal.SENDER_LIMIT if reserved is PersonalSendRefusal.SENDER else Refusal.OTHER_LIMIT
                    )
                code = db.execute(
                    "insert into argus_private.personal_invitations"
                    " (sender_id,recipient_email,delivery_state,reservation_id) values(%s,%s,'sending',%s)"
                    " on conflict(sender_id,recipient_email) do update"
                    " set delivery_state='sending',reservation_id=excluded.reservation_id"
                    " returning id::text",
                    (sender_id, email, reserved),
                ).fetchone()[0]
        except _AcceptedReplay:
            return self.read(sender_id)

        outcome = delivery_outcome(
            lambda: transport(email, code), purpose="Personal invitation", reference=str(reserved),
        )
        with self._pool.connection() as db, db.transaction():
            db.execute(
                "update argus_private.personal_invitations set delivery_state=%s"
                " where id=%s and reservation_id=%s and delivery_state='sending'",
                (outcome, code, reserved),
            )
            if outcome == "accepted":
                return _snapshot(db, sender_id)
        raise InvitationRefused(Refusal.FAILED if outcome == "failed" else Refusal.UNCERTAIN)
