"""Invitation email reservations, their counts and their limit rule."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from enum import Enum, auto
from math import ceil
from typing import Any, Literal, overload
from uuid import UUID

from psycopg import Connection
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.settings_names import setting_aliases

ResendRefusal = Literal[
    "business_invite_resend_cooldown",
    "business_invite_send_cap_reached",
    "business_invite_daily_cap_reached",
]
class PersonalSendRefusal(Enum):
    SENDER = auto()
    ADDRESS = auto()
    DAILY = auto()


DAILY_WINDOW = timedelta(days=1)
#: Every send of one Business in ``DAILY_WINDOW``, first sends included.
BUSINESS_SENDS_PER_DAY = 100
#: Every send from one Business to one address in ``DAILY_WINDOW``, whichever
#: invitation it was for.
ADDRESS_SENDS_PER_DAY = 5


class InviteSendLimits(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    cooldown_seconds: int = Field(
        default=60,
        ge=0,
        validation_alias=setting_aliases("BUSINESS_INVITE_RESEND_COOLDOWN_SECONDS"),
    )
    sends_per_invite: int = Field(
        default=5,
        ge=1,
        validation_alias=setting_aliases("BUSINESS_INVITE_SENDS_PER_INVITE"),
    )
    resends_per_day: int = Field(
        default=20,
        ge=0,
        validation_alias=setting_aliases("BUSINESS_INVITE_RESENDS_PER_DAY"),
    )



class PersonalInviteSendLimits(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    sends_per_sender: int = Field(
        default=10, ge=0, validation_alias="CUADRAO_PERSONAL_INVITE_SENDS_PER_SENDER_DAY"
    )
    sends_per_address: int = Field(
        default=5, ge=0, validation_alias="CUADRAO_PERSONAL_INVITE_SENDS_PER_ADDRESS_DAY"
    )
    sends_per_day: int = Field(
        default=50, ge=0, validation_alias="CUADRAO_PERSONAL_INVITE_SENDS_PER_DAY"
    )


@dataclass(frozen=True)
class PersonalInviteSendCounts:
    sender_sends_today: int
    address_sends_today: int
    total_sends_today: int


def resend_wait_seconds(
    last_sent_at: datetime | None, now: datetime, limits: InviteSendLimits
) -> int:
    """Whole seconds until the cooldown after the last send is over."""

    if last_sent_at is None:
        return 0
    left = limits.cooldown_seconds - (now - last_sent_at).total_seconds()
    return max(0, ceil(left))


@dataclass(frozen=True)
class InviteSendCounts:
    """What a Business already sent, as the limits count it for one invitation."""

    invite_sends: int
    last_sent_at: datetime | None
    address_sends_today: int
    business_sends_today: int
    business_resends_today: int
    now: datetime

    @classmethod
    def read(cls, row: Mapping[str, Any]) -> InviteSendCounts:
        return cls(**{field.name: row[field.name] for field in fields(cls)})


# ``InviteSendCounts`` for each invitation ``i`` of ``%(space_id)s``. The list and
# the send both read these three pieces, so the screen offers what the send allows.
SEND_COUNTS_WITH = (
    "with snapshot as (select clock_timestamp() as now),"
    " today as (select sent_for.email,sent.resend from argus_private.business_invite_sends sent"
    " cross join snapshot join public.business_access_invites sent_for on sent_for.id=sent.invite_id"
    " where sent.space_id=%(space_id)s and sent.sent_at>snapshot.now-%(window)s),"
    " business as (select count(*) as sends,count(*) filter (where resend) as resends from today),"
    " addresses as (select email,count(*) as sends from today group by email) "
)
SEND_COUNTS = (
    "own.sends as invite_sends,own.last_sent_at,coalesce(addresses.sends,0) as address_sends_today,"
    "business.sends as business_sends_today,business.resends as business_resends_today,snapshot.now"
)
SEND_COUNTS_JOINS = (
    " cross join snapshot cross join business left join addresses on addresses.email=i.email"
    " cross join lateral (select count(*) as sends,max(sent_at) as last_sent_at"
    " from argus_private.business_invite_sends where invite_id=i.id) own"
)


@overload
def send_refusal(
    counts: InviteSendCounts, limits: InviteSendLimits, *, resend: bool
) -> tuple[ResendRefusal, int] | None: ...


@overload
def send_refusal(
    counts: PersonalInviteSendCounts, limits: PersonalInviteSendLimits, *, resend: bool = False
) -> tuple[PersonalSendRefusal, int] | None: ...


def send_refusal(
    counts: InviteSendCounts | PersonalInviteSendCounts,
    limits: InviteSendLimits | PersonalInviteSendLimits,
    *,
    resend: bool = False,
) -> tuple[ResendRefusal | PersonalSendRefusal, int] | None:
    """The first limit that refuses a reservation, in its established order."""
    if isinstance(counts, PersonalInviteSendCounts):
        assert isinstance(limits, PersonalInviteSendLimits)
        checks = (
            (counts.sender_sends_today, limits.sends_per_sender, PersonalSendRefusal.SENDER),
            (counts.address_sends_today, limits.sends_per_address, PersonalSendRefusal.ADDRESS),
            (counts.total_sends_today, limits.sends_per_day, PersonalSendRefusal.DAILY),
        )
    else:
        assert isinstance(limits, InviteSendLimits)
        checks = (
            (counts.invite_sends, limits.sends_per_invite, "business_invite_send_cap_reached"),
            (counts.business_sends_today, BUSINESS_SENDS_PER_DAY, "business_invite_daily_cap_reached"),
            (counts.business_resends_today, limits.resends_per_day if resend else None,
             "business_invite_daily_cap_reached"),
            (counts.address_sends_today, ADDRESS_SENDS_PER_DAY, "business_invite_send_cap_reached"),
        )
    for used, cap, reason in checks:
        if cap is not None and used >= cap:
            return reason, 0
    if isinstance(counts, InviteSendCounts) and resend:
        assert isinstance(limits, InviteSendLimits)
        wait = resend_wait_seconds(counts.last_sent_at, counts.now, limits)
        if wait:
            return "business_invite_resend_cooldown", wait
    return None


def reserve_personal_send(
    db: Connection, sender_id: str, recipient: str, limits: PersonalInviteSendLimits,
    *, command_key: UUID | None = None, before_reserve: Callable[[], None] | None = None,
) -> UUID | PersonalSendRefusal:
    """Reserve one personal send; the caller commits before any delivery."""
    from argus.domain.business.access import normalize_email

    email = normalize_email(recipient)
    with db.transaction():
        # Auth erasure locks identity first; then the global personal ledger lock.
        people = db.execute(
            "select id::text from auth.users where id=%s or lower(email)=%s order by id for key share",
            (sender_id, email),
        ).fetchall()
        if (sender_id,) not in people:
            raise LookupError("personal_invite_sender_not_found")
        db.execute("select argus_private.lock_personal_invite_sends()")
        db.execute(
            "update argus_private.business_invite_sends set personal_sender_id=null,personal_recipient_email=null"
            " where invite_id is null and sent_at<=clock_timestamp()-%s"
            " and (personal_sender_id is not null or personal_recipient_email is not null)",
            (DAILY_WINDOW,),
        )
        if before_reserve is not None:
            before_reserve()
        row = db.execute(
            "with snapshot as (select clock_timestamp() as now)"
            " select count(*) filter (where personal_sender_id=%s),"
            " count(*) filter (where personal_recipient_email=%s),count(*)"
            " from argus_private.business_invite_sends cross join snapshot"
            " where invite_id is null and sent_at>snapshot.now-%s",
            (sender_id, email, DAILY_WINDOW),
        ).fetchone()
        counts = PersonalInviteSendCounts(*row)
        refused = send_refusal(counts, limits)
        if refused:
            return refused[0]
        return db.execute(
            "insert into argus_private.business_invite_sends"
            " (personal_sender_id,personal_recipient_email,resend,personal_command_key)"
            " values(%s,%s,false,%s) returning id",
            (sender_id, email, command_key),
        ).fetchone()[0]
