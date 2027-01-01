"""The invite card after a clean 606 or 607: who is offered it, and how often."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg_pool import ConnectionPool

from argus.domain.business.reporting_query import CALENDAR

if TYPE_CHECKING:
    from argus.domain.business.reporting_file import RecordsFile

MAX_SHOWINGS = 3
MONTHS_BETWEEN_SHOWINGS = 3
#: The longest an export waits for a free connection before it goes without a card.
POOL_WAIT_SECONDS = 1.0

_ZONE = ZoneInfo(CALENDAR)


def clean_form(file: RecordsFile) -> Literal["606", "607"] | None:
    """The form of a DGII file that has lines and held nothing back."""

    return file.form if file.row_count and not file.pending_count else None


def export_month(now: datetime) -> date:
    """The first day of the Santo Domingo month ``now`` falls in."""

    return now.astimezone(_ZONE).date().replace(day=1)


def showing_cutoff(now: datetime) -> datetime:
    """A card last shown after this moment is too recent to show again."""

    local = now.astimezone(_ZONE)
    year, month = divmod(local.year * 12 + local.month - 1 - MONTHS_BETWEEN_SHOWINGS, 12)
    day = min(local.day, monthrange(year, month + 1)[1])
    return local.replace(year=year, month=month + 1, day=day)


# One rule for the offer and the count, so a card that is no longer due is never counted.
_DUE = """card.first_clean_month < %(month)s::date
    and card.shown_count < %(max_showings)s
    and (card.last_shown_at is null or card.last_shown_at <= %(cutoff)s::timestamptz)
    and card.closed_at is null
    and not exists (
        select 1 from argus_private.personal_invitations sent
        where sent.sender_id = card.person_id and sent.delivery_state = 'accepted'
    )"""

# The month is kept by the first clean file only; that row is never due in its own month.
_OFFER = f"""
with first_clean as (
    insert into argus_private.personal_invitation_cards (person_id, first_clean_month)
    values (%(person)s::uuid, %(month)s::date)
    on conflict (person_id) do nothing
)
select exists (
    select 1 from argus_private.personal_invitation_cards card
    where card.person_id = %(person)s::uuid and {_DUE}
)
"""

_SHOWN = f"""
update argus_private.personal_invitation_cards card
set shown_count = card.shown_count + 1, last_shown_at = %(now)s::timestamptz
where card.person_id = %(person)s::uuid and {_DUE}
"""

_CLOSED = """
update argus_private.personal_invitation_cards
set closed_at = %(now)s::timestamptz
where person_id = %(person)s::uuid and closed_at is null
"""


def _facts(person_id: UUID | str, now: datetime) -> dict[str, Any]:
    return {
        "person": str(person_id),
        "now": now,
        "month": export_month(now),
        "cutoff": showing_cutoff(now),
        "max_showings": MAX_SHOWINGS,
    }


@contextmanager
def _one_trip(pool: ConnectionPool, wait: float | None = None) -> Iterator[Connection]:
    """A borrowed connection on which one statement is one round trip."""

    with pool.connection(timeout=wait) as db:
        before, db.autocommit = db.autocommit, True
        try:
            yield db
        finally:
            # The pool drops a closed connection, so none goes back changed.
            if not db.closed:
                db.autocommit = before


class InvitationCards:
    """One row per person. Each call is a single statement."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def offer(self, person_id: UUID | str, now: datetime) -> bool:
        """Keeps the month of the person's first clean file and answers whether a card is due."""

        with _one_trip(self._pool, POOL_WAIT_SECONDS) as db:
            return bool(db.execute(_OFFER, _facts(person_id, now)).fetchone()[0])

    def shown(self, person_id: UUID | str, now: datetime) -> None:
        """Counts a showing only while the card is still due, so a second tab or a replay adds none."""

        with _one_trip(self._pool) as db:
            db.execute(_SHOWN, _facts(person_id, now))

    def closed(self, person_id: UUID | str, now: datetime) -> None:
        with _one_trip(self._pool) as db:
            db.execute(_CLOSED, _facts(person_id, now))
