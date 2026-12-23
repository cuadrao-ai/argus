"""How often one Business invitation email may be sent: the limits, what they
count and the one rule."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from math import ceil
from typing import Any, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.settings_names import setting_aliases

ResendRefusal = Literal[
    "business_invite_resend_cooldown",
    "business_invite_send_cap_reached",
    "business_invite_daily_cap_reached",
]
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


def send_refusal(
    counts: InviteSendCounts, limits: InviteSendLimits, *, resend: bool
) -> tuple[ResendRefusal, int] | None:
    """Why this email may not go out now, with the seconds to wait when waiting
    helps. The daily resends and the cooldown bind only Reenviar."""

    if counts.invite_sends >= limits.sends_per_invite:
        return "business_invite_send_cap_reached", 0
    if counts.business_sends_today >= BUSINESS_SENDS_PER_DAY:
        return "business_invite_daily_cap_reached", 0
    if resend and counts.business_resends_today >= limits.resends_per_day:
        return "business_invite_daily_cap_reached", 0
    if counts.address_sends_today >= ADDRESS_SENDS_PER_DAY:
        return "business_invite_send_cap_reached", 0
    wait = resend_wait_seconds(counts.last_sent_at, counts.now, limits) if resend else 0
    return ("business_invite_resend_cooldown", wait) if wait else None
