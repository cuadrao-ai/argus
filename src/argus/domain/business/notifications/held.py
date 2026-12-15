"""What waits for a person in Archivos sin negocio.

``waiting_count`` counts a person's held files for the Ajustes WhatsApp
section. The bell's notice leaves out the files still being read, and lasts
one waiting run: from a file held while nothing waited until nothing waits.
The notice is named by its newest waiting file, and a reading keeps that
file's place. So the notice is unread again when a file arrives after the
reading, and it stays read while files only leave. Files are ordered by
``held_at``, then ``id``; a reading only moves forward in that order.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.whatsapp.held import (
    HeldFile,
    InMemoryHeldFiles,
    PostgresHeldFiles,
    held_read_pending,
)


@dataclass(frozen=True)
class HeldRun:
    newest: str
    newest_at: datetime
    started_at: datetime
    count: int


def waiting_count(files: Iterable[HeldFile]) -> int:
    """The person's held rows still in state ``held``."""

    return sum(row.state == "held" for row in files)


def waiting_run(files: Iterable[HeldFile]) -> HeldRun | None:
    rows = sorted(files, key=lambda row: (row.held_at, row.id))
    first: HeldFile | None = None
    # When the run's last file stopped waiting; None while one still waits.
    until: datetime | None = None
    for row in rows:
        if first is None or (until is not None and row.held_at > until):
            first, until = row, row.settled_at
        elif until is not None:
            until = None if row.settled_at is None else max(until, row.settled_at)
    if first is None or until is not None:
        return None
    newest = rows[max(at for at, row in enumerate(rows) if row.settled_at is None)]
    return HeldRun(newest.id, newest.held_at, first.held_at, waiting_count(rows))


# One row for each file that waits. ``started_at`` is where its run starts when
# no older file waits. The draft comes without its large fields.
_WAITING = """
select w.id::text, w.held_at, w.started_at,
       d.draft - '{proposal,source_text}'::text[], c.lease_until
from (
    select b.*,
           case when b.starts then b.held_at else max(b.held_at)
               filter (where b.starts and b.settled_at is not null)
               over (order by b.held_at, b.id
                     rows between unbounded preceding and 1 preceding)
           end as started_at
    from (
        select h.id, h.user_id, h.connection_id, h.held_at, h.settled_at,
               coalesce(h.held_at > max(h.settled_at)
                   over (order by h.held_at, h.id
                         rows between unbounded preceding and 1 preceding),
                   true) as starts
        from public.whatsapp_held_files h
        where h.user_id = %(user)s and exists (
            select 1 from public.whatsapp_held_files e
            where e.user_id = %(user)s and e.state = 'held')
    ) b
) w
left join public.financial_document_extractions d
    on (d.user_id, d.connection_id) = (w.user_id, w.connection_id)
left join public.financial_source_connections c
    on (c.user_id, c.id) = (w.user_id, w.connection_id)
where w.settled_at is null
order by w.held_at, w.id
"""


def open_run(
    files: PostgresHeldFiles | InMemoryHeldFiles, user_id: str, now: datetime
) -> HeldRun | None:
    """The person's waiting run without the files ``held_read_pending`` names.
    Over Postgres the reply holds only the files that wait."""

    if isinstance(files, InMemoryHeldFiles):
        reading = {
            file.held.id
            for file in files.pending_for_user(user_id)
            if held_read_pending(file.draft, lease_until=file.lease_until, now=now)
        }
        return waiting_run(
            row for row in files.list_for_user(user_id) if row.id not in reading
        )
    with files.pool.connection() as db:
        rows = db.execute(_WAITING, {"user": user_id}).fetchall()
    waiting = [
        (held_id, held_at, started_at)
        for held_id, held_at, started_at, draft, lease_until in rows
        if draft is None
        or not held_read_pending(
            DocumentDraft.model_validate(draft), lease_until=lease_until, now=now
        )
    ]
    if not waiting:
        return None
    newest, newest_at, _ = waiting[-1]
    return HeldRun(newest, newest_at, waiting[0][2], len(waiting))
