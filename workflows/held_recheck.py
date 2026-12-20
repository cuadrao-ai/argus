"""Re-check the saved reads of files that still wait privately."""

from __future__ import annotations

from collections.abc import Callable

from argus.api.documents import record_dispatch_preparation
from argus.domain.business.transactions import lock_owner
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import ExtractionBatch
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.documents.store_postgres import lock_sources
from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings
from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles, held_read_pending
from argus.domain.ingestion.whatsapp.reply_groups import DUE_EVERY
from argus.domain.ingestion.whatsapp.routing import (
    UNREAD_REASONS,
    log_unread_routing,
    route_read,
    unread_reason,
)
from argus.domain.ingestion.whatsapp.senders import taking_files
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from argus.domain.owner_scope import PERSONAL
from argus.domain.postgres_connection import BorrowedConnection
from loguru import logger


class HeldRecheck:
    def __init__(
        self, service: DocumentsService, download_due: Callable[[], None] | None = None
    ) -> None:
        self.service = service
        self.download_due = download_due
        self.files = PostgresHeldFiles(service.store)
        self._next = None
        self._seen: dict[str, tuple[str, bool]] = {}

    def tick(self) -> None:
        now = self.service.hub.clock()
        if self._next is None or now >= self._next:
            self._next = now + DUE_EVERY
            self.run()

    def run(self) -> dict[str, int]:
        counts = dict(senders=0, placed=0, reasons=0, reads=0)
        if not load_whatsapp_settings().intake_enabled:
            self._seen.clear()
            return counts
        if self.download_due is not None:
            versions = self.files.recheck_versions(
                check_downloads_at=self.service.hub.clock()
            )
            if versions.pop("", None) is not None:
                self.download_due()
        else:
            versions = self.files.recheck_versions()
        extraction_on = load_document_extraction_settings().enabled
        self._seen = {user: v for user, v in self._seen.items() if user in versions}
        for user, version in versions.items():
            signature = (version, extraction_on)
            if self._seen.get(user) == signature:
                continue
            counts["senders"] += 1
            try:
                complete = self._sender(user, counts, extraction_on)
            except Exception as error:  # noqa: BLE001
                logger.warning(
                    "Held file re-check left waiting failure_mode={}",
                    type(error).__name__,
                )
            else:
                if complete:
                    self._seen[user] = signature
        return counts

    def _sender(self, user: str, counts: dict[str, int], extraction_on: bool) -> bool:
        now = self.service.hub.clock()
        staged = []
        complete = True
        changed = dict(placed=0, reasons=0, reads=0)
        with self.files.pool.connection() as db, db.transaction():
            lock_owner(db, user)
            lock_sources(db, user)
            service = self.service.on_connection(db, recovers=False)
            eligible = taking_files(db, user)
            identities = {space: tax.value for space, (tax, _) in eligible.items()}
            link = PostgresWhatsAppStore(BorrowedConnection(db)).active_capture_link(user)
            seen: set[str] = set()
            for row, source, reading in self.files.recheck_inputs(db, user):
                if row.connection_id in seen:
                    continue
                seen.add(row.connection_id)
                draft = source.draft
                if held_read_pending(draft, lease_until=source.lease_until, now=now):
                    continue
                try:
                    if reading is not None:
                        batch = ExtractionBatch.model_validate(reading)
                        if route_read(identities, batch).route == row.reason:
                            continue
                        with db.transaction():
                            routed = service._route_held(
                                db, row, batch, trigger="recheck", eligible=eligible, source=source
                            )
                        if routed:
                            staged.append((draft, routed))
                            changed["placed"] += 1
                        else:
                            changed["reasons"] += 1
                        continue
                    linked = link == row.sender_link_id
                    if (
                        identities and linked and row.reason == "no_eligible_business"
                        and draft.status == "saved" and draft.source_available and extraction_on
                    ):
                        with db.transaction():
                            if not self.files.requeue(db, user, row.connection_id, reason="no_eligible_business"):
                                continue
                            service.queue(
                                user_id=user, connection_id=row.connection_id, consent=True,
                                scope=PERSONAL, expected_version=draft.version,
                            )
                            record_dispatch_preparation(service, user, row.connection_id, scope=PERSONAL)
                        log_unread_routing(row.connection_id, "read_restarted", "recheck", len(eligible))
                        changed["reads"] += 1
                    elif row.reason not in UNREAD_REASONS:
                        reason = unread_reason(eligible=bool(identities), linked=linked)
                        with db.transaction():
                            self.files.set_reason(db, user, row.connection_id, reason, now)
                        log_unread_routing(row.connection_id, reason, "recheck", len(eligible))
                        changed["reasons"] += 1
                except Exception as error:  # noqa: BLE001
                    complete = False
                    logger.warning("Held file re-check left waiting connection_id={} failure_mode={}",
                                   row.connection_id, type(error).__name__)
        for key, count in changed.items():
            counts[key] += count
        for draft, routed in staged:
            self.service._land_routed(user, draft, routed)
        return complete
