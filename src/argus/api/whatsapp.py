"""WhatsApp intake wiring, exposure gate and the Business destination.

Default-off behind ``CUADRAO_WHATSAPP_INTAKE_ENABLED`` and nested inside the
document surface and the Business pilot. Receipts go to an eligible Business
or wait privately for the linked sender. Every route but unlinking answers 404 when off.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import dataclass, replace
from hashlib import sha256

import httpx
from fastapi import Depends, HTTPException, Request
from loguru import logger
from psycopg import Connection

from argus.api import state as api_state
from argus.api.business_spaces import (
    business_access,
    business_spaces,
)
from argus.api.dependencies import problem
from argus.api.documents import documents_service, record_dispatch_preparation
from argus.api.ingestion import IngestionContext, ingestion_hub, require_ingestion_context
from argus.domain.business import analytics as business_analytics
from argus.domain.business.access import AccessStore, GrantedSpace, PostgresAccessStore
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.business.spaces import SpaceStore
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.service import (
    DocumentsService,
    document_ref,
)
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.ingestion.secrets import SecretBox
from argus.domain.ingestion.whatsapp.config import (
    WhatsAppSettings,
    load_whatsapp_settings,
)
from argus.domain.ingestion.whatsapp.downloads import DownloadCodec
from argus.domain.ingestion.whatsapp.held import MARK, PostgresHeldFiles, held_files
from argus.domain.ingestion.whatsapp.identity import WhatsAppKeys
from argus.domain.ingestion.whatsapp.intake import (
    Captured,
    CaptureRejected,
    WhatsAppIntake,
)
from argus.domain.ingestion.whatsapp.media import GraphMedia
from argus.domain.ingestion.whatsapp.replies import CloudApiTransport
from argus.domain.ingestion.whatsapp.reply_groups import ReplyGroupCodec
from argus.domain.ingestion.whatsapp.routing import log_unread_routing, unread_reason
from argus.domain.ingestion.whatsapp.senders import (
    SenderBusinesses,
    postgres_senders,
    preparing_businesses,
)
from argus.domain.ingestion.whatsapp.store import (
    InMemoryWhatsAppStore,
    SenderLink,
    Settlement,
    WhatsAppStore,
)
from argus.domain.owner_scope import PERSONAL, BusinessSpace, scope_of

WEBHOOK_PATH = "/api/v1/webhooks/whatsapp"


_REJECTED_CAPTURE = {
    "document_too_large": "whatsapp_media_too_large",
    "unsupported_media_type": "whatsapp_media_unsupported",
}


@dataclass(frozen=True)
class _PrivateCopy:
    held_id: str
    connection_id: str
    active: bool


def _private_copy(
    documents: DocumentsService, person: str, digest: str
) -> _PrivateCopy | None:
    files = held_files(documents.store)
    if isinstance(files, PostgresHeldFiles):
        with files.pool.connection() as db:
            found = db.execute(
                "select h.id::text, h.connection_id::text, h.state in ('pending','held') "
                "from public.whatsapp_held_files h join public.financial_document_extractions d "
                "on d.user_id=h.user_id and d.connection_id=h.connection_id "
                "where h.user_id=%s and d.source_sha256=%s and h.state in ('pending','held','assigned') "
                "order by (h.state in ('pending','held')) desc, h.held_at desc nulls last, h.id desc limit 1",
                (person, digest),
            ).fetchone()
        return _PrivateCopy(*found) if found else None
    recent = sorted(
        files.list_for_user(person),
        key=lambda h: (h.state in ("pending", "held"), h.held_at is not None, h.held_at, h.id),
        reverse=True,
    )
    for row in recent:
        if row.state != "expired":
            draft = documents.store.draft(user_id=person, connection_id=row.connection_id)
            if draft and draft.sha256 == digest:
                return _PrivateCopy(row.id, row.connection_id, row.state in ("pending", "held"))
    return None


class DocumentsDestination:
    """Keep new files private until they have a read."""

    def __init__(
        self,
        documents: DocumentsService,
        store: WhatsAppStore,
    ) -> None:
        self.documents, self.store = documents, store

    async def capture(
        self,
        *,
        owner_id: str,
        content: bytes,
        filename: str,
        media_type: str,
        source_text: str | None = None,
    ) -> Captured:
        grants = await asyncio.to_thread(self.store.eligible_businesses, owner_id)
        digest = sha256(content).hexdigest()
        previous = await asyncio.to_thread(
            _private_copy, self.documents, owner_id, digest
        )
        if previous and previous.active:
            return Captured(previous.connection_id, True, owner_id, None)
        if grants:
            match = await asyncio.to_thread(self._saved_business_copy, digest, grants)
            if match is not None:
                return match
            refs = [
                document_ref(g.owner_id, BusinessSpace(g.space_id), digest)
                for g in grants
            ]
            existing = await asyncio.to_thread(
                self.store.previous_business_copy, owner_id, refs
            )
            if existing:
                return Captured(
                    existing.connection_id,
                    True,
                    existing.custodian,
                    existing.space_id,
                    previous_business_copy=True,
                )
        if previous:
            return Captured(previous.connection_id, True, owner_id, None)
        try:
            outcome = await self.documents.upload(
                user_id=owner_id,
                content=content,
                filename=filename,
                media_type=media_type,
                source_text=source_text,
                scope=PERSONAL,
                namespace=MARK,
                defer_capture=True,
            )
        except DocumentExtractionError as error:
            raise CaptureRejected(
                _REJECTED_CAPTURE.get(error.code, "whatsapp_media_invalid")
            ) from None
        return Captured(
            outcome.connection_id,
            already_held=outcome.replayed,
            storage_user_id=owner_id,
            space_id=None,
        )

    def _saved_business_copy(self, digest: str, grants: tuple[GrantedSpace, ...]) -> Captured | None:
        if not isinstance(self.documents.store, PostgresDocumentStore):
            return None
        owners = {grant.space_id: grant.owner_id for grant in grants}
        with PostgresHeldFiles(self.documents.store).pool.connection() as db:
            known = self.documents.store.saved_hash(db, digest, list(owners))
        if known is None:
            return None
        space, connection_id = known
        return Captured(connection_id, True, owners[space], space, previous_business_copy=True)

    def prepare(
        self,
        connection: Connection | None,
        settlement: Settlement,
        message_key: bytes,
        *,
        rollback: ExitStack | None = None,
    ) -> Settlement:
        person, custodian = settlement.destination_owner_id, settlement.storage_user_id
        connection_id = settlement.connection_id
        assert person and custodian and connection_id and settlement.sender_link_id
        if connection is None:
            documents = self.documents
            grants = self.store.eligible_businesses(person)
        else:
            documents = self.documents.on_connection(connection)
            grants = postgres_senders(connection).eligible_businesses(person)
        scope = scope_of(settlement.space_id)
        draft = documents.get(user_id=custodian, connection_id=connection_id, scope=scope)
        if isinstance(scope, BusinessSpace):
            reachable = any(
                g.space_id == scope.space_id and g.owner_id == custodian for g in grants
            )
            if reachable and settlement.previous_business_copy:
                return settlement
            # A legacy copy can only be reused while it is still reachable.
            original = settlement.original
            assert original is not None
            private = documents._upload(
                user_id=person,
                content=original.content,
                filename=original.filename,
                media_type=original.media_type,
                source_text=original.caption,
                scope=PERSONAL,
                consent=False,
                proposal=None,
                on_capture=None,
                defer_capture=True,
                namespace=MARK,
            )
            if not draft.source_available:
                documents.hub.connections.disconnect(
                    user_id=custodian,
                    connection_id=connection_id,
                    now=documents.hub.clock(),
                )
                documents.store.forget(user_id=custodian, connection_id=connection_id)
            connection_id = private.connection_id
            settlement = replace(
                settlement,
                storage_user_id=person,
                space_id=None,
                connection_id=connection_id,
            )

        previous = _private_copy(documents, person, draft.sha256)
        if previous is not None:
            if previous.active:
                return replace(
                    settlement, connection_id=previous.connection_id, duplicate=True
                )
            original = settlement.original
            assert original is not None
            if rollback is not None:
                rollback.callback(
                    self.documents.discard_unpublished_held_copy,
                    user_id=person,
                    message_key=message_key,
                    digest=draft.sha256,
                )
            reopened = documents.reopen_held_delivery(
                user_id=person,
                previous_id=previous.held_id,
                message_key=message_key,
                content=original.content,
                filename=original.filename,
                media_type=original.media_type,
                source_text=original.caption,
            )
            connection_id = reopened.connection_id
            settlement = replace(settlement, connection_id=connection_id)
        route_saved = connection is not None and (
            documents.store.get(user_id=person, connection_id=connection_id) is not None
        )
        reading = bool(grants) and connection is not None and not route_saved
        reason = None if reading or route_saved else unread_reason(eligible=False)
        held = held_files(documents.store).hold(
            user_id=person,
            sender_link_id=settlement.sender_link_id,
            provider_message_key=message_key,
            connection_id=connection_id,
            reason=reason,
            now=documents.hub.clock(),
        )
        published = documents.publish_capture(
            user_id=person, connection_id=connection_id, scope=PERSONAL
        )
        if reason is not None:
            log_unread_routing(connection_id, reason, "arrival")
        if route_saved:
            return replace(settlement, duplicate=False, route_held_id=held.id)
        if reading:
            documents.queue(
                user_id=person,
                connection_id=connection_id,
                consent=True,
                expected_version=published.version,
                scope=PERSONAL,
            )
            record_dispatch_preparation(documents, person, connection_id, scope=PERSONAL)
        return replace(settlement, duplicate=False, reading=reading)

    def route_saved(self, db: Connection, staged: Settlement) -> Settlement:
        person, held_id = staged.destination_owner_id, staged.route_held_id
        assert person and held_id
        documents = self.documents.on_connection(db)
        routed = documents.route_saved_hold(user_id=person, held_id=held_id)
        if routed is None:
            return staged
        business, outcome = routed
        return replace(
            staged,
            connection_id=outcome.connection_id,
            space_id=business,
            storage_user_id=documents.store.owner(connection_id=outcome.connection_id),
            report_arrival=not outcome.replayed,
            reading=outcome.status == "queued",
        )

    @staticmethod
    def report_arrival(settled: Settlement) -> None:
        original = settled.original
        assert original and settled.space_id and settled.destination_owner_id
        business_analytics.document_received(
            channel="whatsapp",
            business_id=settled.space_id,
            user_id=settled.destination_owner_id,
            media_type=original.media_type,
            size_bytes=len(original.content),
        )

    def discard(self, db: Connection | None, staged: Settlement) -> None:
        """Remove an unpublished draft while the settlement still holds its owner lock."""
        user, connection_id = staged.storage_user_id, staged.connection_id
        assert user and connection_id
        documents = self.documents.on_connection(db) if db is not None else self.documents
        draft = documents.store.draft(user_id=user, connection_id=connection_id)
        if draft is not None and not draft.source_available:
            documents.hub.connections.disconnect(
                user_id=user, connection_id=connection_id, now=documents.hub.clock()
            )
            documents.store.forget(user_id=user, connection_id=connection_id)


@dataclass(frozen=True)
class WhatsAppRuntime:
    intake: WhatsAppIntake
    settings: WhatsAppSettings


_runtime: WhatsAppRuntime | None = None


def whatsapp_runtime() -> WhatsAppRuntime | None:
    return _runtime


def configure_whatsapp(runtime: WhatsAppRuntime | None) -> None:
    global _runtime
    _runtime = runtime


def build_whatsapp(
    settings: WhatsAppSettings,
    *,
    documents: DocumentsService,
    spaces: SpaceStore,
    access: AccessStore,
    store: WhatsAppStore,
    client: httpx.AsyncClient,
    app_origin: str | None = None,
) -> WhatsAppRuntime:
    return WhatsAppRuntime(
        build_whatsapp_intake(
            settings,
            documents=documents,
            store=store,
            client=client,
            app_origin=app_origin,
            box=settings.sealing_box,
        ),
        settings,
    )


def build_whatsapp_intake(
    settings: WhatsAppSettings,
    *,
    documents: DocumentsService,
    store: WhatsAppStore,
    client: httpx.AsyncClient,
    app_origin: str | None = None,
    box: SecretBox | None = None,
) -> WhatsAppIntake:
    access_token = settings.access_token.get_secret_value()
    max_bytes = load_document_extraction_settings().max_bytes
    # Built once; whether it is used is re-read from the setting at each send.
    transport = CloudApiTransport(
        client=client,
        access_token=access_token,
        phone_number_id=settings.phone_number_id,
        graph_api_version=settings.graph_api_version,
    )
    keys = WhatsAppKeys(settings.sender_key.get_secret_value())
    box = box or documents.hub.box
    reply_codec = ReplyGroupCodec(box, keys) if box is not None else None
    intake = WhatsAppIntake(
        store=store,
        keys=keys,
        media=GraphMedia(
            client=client,
            access_token=access_token,
            graph_api_version=settings.graph_api_version,
            max_bytes=max_bytes,
        ),
        destination=DocumentsDestination(documents, store),
        clock=documents.hub.clock,
        transport=transport,
        app_origin=app_origin,
        max_bytes=max_bytes,
        send_enabled=lambda: load_whatsapp_settings().replies_ready,
        reply_codec=reply_codec,
        download_codec=DownloadCodec(box) if box is not None else None,
        intake_enabled=lambda: load_whatsapp_settings().intake_ready,
    )
    return intake


def start_whatsapp(app: object) -> None:
    settings = load_whatsapp_settings()
    documents = documents_service()
    spaces = business_spaces()
    access = business_access()
    if not settings.webhook_ready or documents is None or spaces is None or access is None:
        configure_whatsapp(None)
        return
    try:
        pool = getattr(getattr(app, "state", None), "financial_accounts_pool", None)
        if api_state.PERSISTENCE_MODE == "supabase":
            if pool is None:
                configure_whatsapp(None)
                return
            from argus.domain.ingestion.whatsapp.store_postgres import (
                PostgresWhatsAppStore,
            )

            store = PostgresWhatsAppStore(pool)
        else:
            store = InMemoryWhatsAppStore(documents.hub.connections, access, eligible_sender_businesses)
        configure_whatsapp(
            build_whatsapp(
                settings,
                documents=documents,
                spaces=spaces,
                access=access,
                store=store,
                client=httpx.AsyncClient(),
                app_origin=settings.app_origin,
            )
        )
    except Exception as exc:
        logger.warning(
            "WhatsApp intake failed to start; it stays off",
            failure_mode=type(exc).__name__,
        )
        configure_whatsapp(None)


def unavailable_problem(request: Request) -> HTTPException:
    return problem(
        request,
        status_code=404,
        code="whatsapp_unavailable",
        title="Not Found",
        detail="WhatsApp intake is not available.",
    )


def whatsapp_receiving_available(person_id: str | None = None, space_id: str | None = None) -> bool:
    """A preparer may open settings even while their Business setup is incomplete."""
    documents = documents_service()
    ready = bool(
        whatsapp_runtime() is not None
        and load_whatsapp_settings().webhook_ready
        and load_document_extraction_settings().enabled
        and documents is not None
        and documents.hub is ingestion_hub()
    )
    if not ready or person_id is None:
        return ready
    if space_id is not None:
        return any(g.space_id == space_id for g in eligible_sender_businesses(person_id))
    access = business_access()
    return bool(access and preparing_businesses(access, person_id))


def sender_link(person_id: str) -> SenderLink | None:
    """The person's linked number, read once for `GET /whatsapp/link` and for the workspace."""
    runtime = whatsapp_runtime()
    if runtime is None:
        return None
    return runtime.intake.store.destination_link(destination_owner_id=person_id)


def whatsapp_settings_available(
    person_id: str, *, linked: bool | None = None, held_count: int | None = None
) -> bool:
    """Whether Ajustes lists WhatsApp for this person.

    A fact the caller already read is passed in. One left as None is read here, only until the first yes."""
    if not whatsapp_receiving_available():
        return False
    if linked or held_count or whatsapp_receiving_available(person_id):
        return True
    if linked is None and sender_link(person_id) is not None:
        return True
    if held_count is None:
        documents = documents_service()
        assert documents is not None
        held_count = held_files(documents.store).waiting_count(person_id)
    return held_count > 0


def whatsapp_receiving_channel(person_id: str, space_id: str) -> dict[str, bool | str | None]:
    """The workspace's WhatsApp answer. The link is the person's, and is stated only while they can receive here."""
    available = whatsapp_receiving_available(person_id, space_id)
    link = sender_link(person_id) if available else None
    return {
        "available": available,
        "linked": link is not None,
        "last4": link.last4 if link else None,
    }


def require_whatsapp_surface(request: Request) -> WhatsAppRuntime:
    """Flag first, before signatures or sessions, so an off surface looks absent."""
    if not whatsapp_receiving_available():
        raise unavailable_problem(request)
    runtime = whatsapp_runtime()
    assert runtime is not None
    return runtime


def whatsapp_history_store() -> WhatsAppStore | None:
    """Read captured receipts through the existing Business document authority."""
    runtime = whatsapp_runtime()
    if runtime is not None:
        return runtime.intake.store
    documents = documents_service()
    if documents is None:
        return None
    authority = getattr(documents.business_actions, "authority", None)
    pool = getattr(authority, "pool", None)
    if pool is None:
        return None
    from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore

    return PostgresWhatsAppStore(pool)


def link_store() -> WhatsAppStore | None:
    """Where a person's sender link lives, whatever the flags say.

    The running intake's store when intake is up. Otherwise the durable tables
    through the process-owned business pool, as deletion uses too. None in memory mode without intake: nothing here holds a
    link. None as well when Postgres cannot be reached."""

    runtime = whatsapp_runtime()
    if runtime is not None:
        return runtime.intake.store
    if api_state.PERSISTENCE_MODE != "supabase" or not api_state.DATABASE_URL:
        return None
    from argus.api.account_deletion_runtime import deletion_pool
    from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore

    return PostgresWhatsAppStore(deletion_pool(api_state.DATABASE_URL))


@dataclass(frozen=True)
class WhatsAppSenderContext:
    runtime: WhatsAppRuntime
    person_id: str
    link: SenderLink | None


def _memory_tax_id(space_id: str) -> TaxId | None:
    # Fiscal profiles are stored only in Postgres.
    return None


def eligible_sender_businesses(person_id: str) -> tuple[GrantedSpace, ...]:
    return tuple(grant for grant, _ in sender_businesses_with_tax_ids(person_id))


def sender_businesses_with_tax_ids(person_id: str) -> tuple[tuple[GrantedSpace, TaxId], ...]:
    access = business_access()
    documents = documents_service()
    if access is None or documents is None:
        return ()
    if isinstance(access, PostgresAccessStore):
        with access.pool.connection() as db:
            return postgres_senders(db).with_tax_ids(person_id)
    reading = documents.business_receipt_consent
    if reading is None:
        return ()
    eligible = SenderBusinesses(
        access, _memory_tax_id, lambda g: reading.status(g.space_id, g.owner_id)
    ).with_tax_ids(person_id)
    spaces = business_spaces()
    return tuple(
        (replace(grant, name=space.name), tax_id)
        for grant, tax_id in eligible if spaces and (space := spaces.get(grant.space_id))
    )


def require_whatsapp_sender(
    runtime: WhatsAppRuntime = Depends(require_whatsapp_surface),  # noqa: B008
    context: IngestionContext = Depends(require_ingestion_context),  # noqa: B008
) -> WhatsAppSenderContext:
    return WhatsAppSenderContext(runtime, context.user_id, sender_link(context.user_id))
