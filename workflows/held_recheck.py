"""A held WhatsApp file lands on its own once a Business can take it.

A file waits with its sender when its read names no Business that can take
it: the Business does not exist yet, has no fiscal ID saved, or has reading
off. The document worker's upkeep runs this pass once a minute. One statement
asks which senders have a held file and whether anything that decides where
their files go has changed (``held_states``). A sender with no change costs
nothing more. For a sender with a change, the pass reads their Businesses and
their held files once, and acts only on the files whose answer changed:

- a file with a saved read goes through the one routing rule again
  (``DocumentsService.route_held_again``), which lands it or stores its reason;
- a file that had no Business to be read for is queued to be read, and its
  read routes it when it ends;
- an unread file that still shows a reason only a read can give gets the true one.

What this worker has settled is kept in memory. A restart checks every
sender once. Two workers, or a repeat, place a file once: the assignment
lock and the held state decide.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta

from argus.api.documents import record_dispatch_preparation
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import ExtractionBatch
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings
from argus.domain.ingestion.whatsapp.held import (
    PendingFile,
    PostgresHeldFiles,
    held_read_pending,
    held_states,
    set_reason,
)
from argus.domain.ingestion.whatsapp.routing import (
    UNREAD_REASONS,
    route_read,
    unread_reason,
)
from argus.domain.ingestion.whatsapp.senders import postgres_senders
from argus.domain.owner_scope import PERSONAL, BusinessSpace
from loguru import logger

RECHECK_EVERY = timedelta(minutes=1)
# A sender whose pass failed is left alone this long, changed or not.
RETRY_AFTER = timedelta(minutes=10)


class HeldRecheck:
    """The documents worker's sweep loop calls ``tick`` every 30 seconds; it
    runs at most once per ``every``."""

    def __init__(
        self, service: DocumentsService, *, every: timedelta = RECHECK_EVERY
    ) -> None:
        self.service, self.every = service, every
        self.files = PostgresHeldFiles(service.store)
        self._next: datetime | None = None
        # Per sender: the state this worker last checked to the end.
        self._settled: dict[str, str] = {}
        self._retry_at: dict[str, datetime] = {}

    def tick(self) -> None:
        now = self.service.hub.clock()
        if self._next is not None and now < self._next:
            return
        self._next = now + self.every
        if load_whatsapp_settings().intake_enabled:
            self.run()

    def run(self) -> dict[str, int]:
        now = self.service.hub.clock()
        with self.files.pool.connection() as db:
            states = held_states(db)
        self._settled = {
            user: state
            for user, state in self._settled.items()
            if states.get(user) == state
        }
        self._retry_at = {
            user: at for user, at in self._retry_at.items() if user in states and at > now
        }
        counts = dict(senders=0, placed=0, reasons=0, reads=0)
        for user, state in states.items():
            if user in self._settled or user in self._retry_at:
                continue
            counts["senders"] += 1
            if self._check(user, now, counts):
                # The state from before the pass: what the pass itself changed
                # is checked once more on the next run, and then it is settled.
                self._settled[user] = state
            else:
                self._retry_at[user] = now + RETRY_AFTER
        if counts["senders"]:
            text = " ".join(f"{name}={value}" for name, value in counts.items())
            logger.bind(**counts).info(f"whatsapp_held_recheck {text}")
        return counts

    def _check(self, user: str, now: datetime, counts: dict[str, int]) -> bool:
        """One sender's files against their Businesses as they are now. False
        when a file could not be settled."""
        with self.files.pool.connection() as db, db.transaction():
            eligible = {
                grant.space_id: tax_id.value
                for grant, tax_id in postgres_senders(db).with_tax_ids(user)
            }
            files = self.files.with_reads(db, user)
            link = db.execute(
                "select id::text from public.whatsapp_sender_links"
                " where destination_owner_id=%s and status='active'",
                (user,),
            ).fetchone()
        reads_start = load_document_extraction_settings().enabled
        settled = True
        for pending, read in files:
            linked = link is not None and link[0] == pending.held.sender_link_id
            try:
                done = self._file(pending, read, eligible, linked, reads_start, now)
            except Exception as error:  # noqa: BLE001
                settled = False
                logger.warning(
                    "Held file re-check failed; it is tried again later",
                    connection_id=pending.held.connection_id,
                    failure_mode=getattr(error, "code", type(error).__name__),
                )
            else:
                if done:
                    counts[done] += 1
        return settled

    def _file(
        self,
        pending: PendingFile,
        read: ExtractionBatch | None,
        eligible: Mapping[str, str],
        linked: bool,
        reads_start: bool,
        now: datetime,
    ) -> str | None:
        """What changed for one file: ``placed``, ``reasons``, ``reads`` or nothing."""
        held, draft = pending.held, pending.draft
        if held_read_pending(draft, lease_until=pending.lease_until, now=now):
            # Its read is under way and routes it when it ends.
            return None
        if read is not None:
            route = route_read(eligible, read).route
            if not isinstance(route, BusinessSpace) and route == held.reason:
                return None
            placed = self.service.route_held_again(user_id=held.user_id, held_id=held.id)
            return "placed" if placed else "reasons"
        if held.reason == "no_eligible_business":
            ready = draft.status == "saved" and draft.source_available
            if eligible and linked and ready and reads_start:
                return "reads" if self._read(pending) else None
            return None
        if held.reason in UNREAD_REASONS:
            return None
        true_reason = unread_reason(eligible=bool(eligible), linked=linked)
        with self.files.assignment(held.user_id, held.id) as (db, row):
            if row is None or row.state != "held" or row.reason != held.reason:
                return None
            store = self.service.on_connection(db).store
            if store.get(user_id=held.user_id, connection_id=row.connection_id):
                return None
            set_reason(db, held.user_id, row.connection_id, true_reason)
        return "reasons"

    def _read(self, pending: PendingFile) -> bool:
        """Queue the read of a file that waited for a Business, as its arrival
        would have. The read is charged, and refused, like any held read."""
        held = pending.held
        with self.files.assignment(held.user_id, held.id) as (db, row):
            if row is None or row.state != "held" or row.reason != held.reason:
                return False
            scoped = self.service.on_connection(db)
            scoped.queue(
                user_id=held.user_id,
                connection_id=row.connection_id,
                consent=True,
                scope=PERSONAL,
                expected_version=pending.draft.version,
            )
            record_dispatch_preparation(
                scoped, held.user_id, row.connection_id, scope=PERSONAL
            )
            set_reason(db, held.user_id, row.connection_id, unread_reason(eligible=True))
        return True
