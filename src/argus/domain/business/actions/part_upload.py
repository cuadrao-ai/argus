"""A part's custody and its source link commit together. No second reader."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from argus.domain.business import annotations
from argus.domain.business.actions import mutations, parts, plans
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import (
    Applied,
    AttachmentPreparationBinding,
    ExistingDraft,
)
from argus.domain.business.contracts.parts import AddedPart, AddPartCommand, PartChange
from argus.domain.business.transactions import (
    ActionTransaction,
    capture_transaction,
    transaction,
)
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.preparation import (
    require_page_limit,
    source_pages,
    validate_source,
)
from argus.domain.ingestion.documents.service import stored_filename
from argus.domain.ingestion.reconcile.model import ImportEvent

if TYPE_CHECKING:
    from argus.domain.business.receipt_consent import BusinessReceiptConsentStore
    from argus.domain.business.scope import BusinessScope
    from argus.domain.business.service import BusinessService


def _eligible(tx: ActionTransaction, command: AddPartCommand) -> tuple[ImportEvent, dict]:
    parts.require_part_member(tx.authorization)
    event = parts.open_record(tx, command.draft_id)
    rows = parts.files(tx, event.id)
    parts.require_one([row["receipt_part"] for row in rows])
    return event, rows[0]


def _replay(saved: dict | None) -> AddedPart | None:
    return (
        AddedPart.model_validate(saved["outcome"]["annotation_result"])
        if saved and saved["outcome"]
        else None
    )


def _attached(
    tx: ActionTransaction,
    command: AddPartCommand,
    key: str,
    receipt_id: UUID,
    checked_source: UUID,
    consent: BusinessReceiptConsentStore | None,
) -> AddedPart:
    if seen := _replay(plans.receipt(tx, key, command)):
        return seen
    event, original = _eligible(tx, command)
    if original["source_id"] != checked_source:
        raise ActionError("stale_version", "stale_version")
    if tx.rows(
        "select 1 from public.business_sources where space_id=%s and connection_id=%s"
        " union select 1 from public.financial_import_observations o join public.financial_source_connections c on c.id=o.connection_id"
        " where c.owner_space_id=%s and c.id=%s limit 1",
        (tx.context.actor.space_id, receipt_id, tx.context.actor.space_id, receipt_id),
    ):
        raise ActionError("invalid_input", "business_parts_file_already_linked")
    [row] = tx.rows(
        "select draft from public.financial_document_extractions where user_id=%s and connection_id=%s",
        (tx.context.owner_id, receipt_id),
    )
    document = DocumentDraft.model_validate(row["draft"])
    if document.source_available:
        raise ActionError("invalid_input", "business_parts_file_already_linked")
    if document.status == "queued":
        permission = (
            consent.status_on_connection(
                tx.connection,
                str(tx.context.actor.space_id),
                tx.context.owner_id,
                lock=True,
            )
            if consent is not None
            else {}
        )
        if not document.reading_allowed(permission):
            # The setting may change while storing the bytes. Publish the
            # exact same saved state as an upload that began with reading off.
            tx.rows(
                "update public.financial_document_extractions set draft=draft||%s"
                " where connection_id=%s and user_id=%s",
                (
                    Jsonb(
                        {
                            "status": "saved",
                            "consent": False,
                            "business_reading_consent_id": None,
                        }
                    ),
                    receipt_id,
                    tx.context.owner_id,
                ),
            )
    source_id = mutations.receipt_source(tx, document)
    tx.rows(
        "insert into public.business_draft_sources(space_id,draft_id,source_id,receipt_part)"
        " values (%s,%s,%s,true)",
        (tx.context.actor.space_id, event.id, source_id),
    )
    event = annotations.save_annotation(
        tx,
        event,
        source_ids=(source_id,),
        part_change=PartChange(
            action="added",
            other_receipt_id=receipt_id,
        ),
    )
    result = AddedPart(draft_id=event.id, version=event.version, receipt_id=receipt_id)
    annotations.finish(tx, key, result)
    return result


async def add(
    service: BusinessService,
    scope: BusinessScope,
    draft_id: UUID,
    filename: str,
    media_type: str,
    content: bytes,
    key: str,
) -> tuple[AddedPart, bool]:
    store = service.imports.store
    command = AddPartCommand(
        draft_id=draft_id,
        filename=stored_filename(filename),
        sha256=sha256(content).hexdigest(),
        media_type=media_type,
    )

    def preflight() -> AddedPart | UUID:
        with transaction(store.authority, store.context, "prepare") as tx:
            receipt = plans.receipt(tx, key, command)
            if saved := _replay(receipt):
                return saved
            _, row = _eligible(tx, command)
            validate_source(content, media_type)
            settings = load_document_extraction_settings()
            require_page_limit(
                parts.part_pages(tx, row, service.documents.store, settings)
                + source_pages(content, media_type, settings),
                settings,
            )
            if receipt is None:
                plans.start_receipt(tx, key, command)
            return row["source_id"]

    checked = await asyncio.to_thread(preflight)
    if isinstance(checked, AddedPart):
        return checked, False

    result = None

    def captured(connection: Connection, connection_id: str) -> None:
        nonlocal result
        with capture_transaction(connection, store.context) as tx:
            result = _attached(
                tx,
                command,
                key,
                UUID(connection_id),
                checked,
                service.documents.business_receipt_consent,
            )

    receipt = await service.upload(
        scope,
        content=content,
        filename=command.filename,
        media_type=media_type,
        consent=False,
        on_capture=captured,
    )
    assert result is not None
    return result, receipt.status == "queued"


def current_target(
    tx: ActionTransaction, connection_id: UUID | str
) -> ExistingDraft | None:
    rows = tx.rows(
        "select e.id,e.version from public.business_draft_sources l"
        " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
        " join public.financial_import_events e on e.id=l.draft_id and e.owner_space_id=l.space_id"
        " join public.business_draft_revisions r on r.space_id=l.space_id and r.draft_id=l.draft_id"
        " and r.part_change->>'action'='added' and r.part_change->>'other_receipt_id'=s.connection_id::text"
        " where l.space_id=%s and e.user_id=%s and s.connection_id=%s and l.receipt_part"
        " and e.state='open'",
        (tx.context.actor.space_id, tx.context.owner_id, connection_id),
    )
    return (
        ExistingDraft(draft_id=rows[0]["id"], version=rows[0]["version"])
        if rows
        else None
    )


def finish(tx: ActionTransaction, binding: AttachmentPreparationBinding) -> Applied:
    """Only this exact file's linked, open draft receives its late reading."""
    target = current_target(tx, binding.connection_id)
    if target is None:
        return Applied(outcome="applied")
    event = mutations.event_at(tx, target)
    return parts.save_projection(
        tx,
        event,
        parts.files(tx, event.id),
        restore=False,
        change=PartChange(action="filled", other_receipt_id=binding.connection_id),
    )
