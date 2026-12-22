"""A second file added to a record: its custody and its link commit
together, and the one reading of both files lands on the record."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID

from psycopg import Connection

from argus.domain.business import annotations
from argus.domain.business.actions import mutations, parts, plans
from argus.domain.business.actions.facts import facts_of
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import (
    Applied,
    AttachmentPreparationBinding,
    ExistingDraft,
)
from argus.domain.business.contracts.parts import AddedPart, AddPartCommand, PartChange
from argus.domain.business.document_type import PRINTED_PARTIES, require_type_kind
from argus.domain.business.receipt_documents import child_read
from argus.domain.business.receipt_parts import keep_person_set, person_set
from argus.domain.business.record_origin import UploadIntake
from argus.domain.business.transactions import (
    ActionTransaction,
    capture_transaction,
    transaction,
)
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import DocumentDraft, ExtractionBatch
from argus.domain.ingestion.documents.preparation import (
    require_page_limit,
    source_pages,
    validate_source,
)
from argus.domain.ingestion.documents.service import stored_filename
from argus.domain.ingestion.reconcile.model import ImportEvent

if TYPE_CHECKING:
    from argus.domain.business.scope import BusinessScope
    from argus.domain.business.service import BusinessService


def _eligible(tx: ActionTransaction, command: AddPartCommand) -> tuple[ImportEvent, dict]:
    parts.require_part_member(tx.authorization)
    event = parts.open_record(tx, command.draft_id)
    parts.require_joinable(tx, [event], adding=True)
    return event, parts.files(tx, event.id)[0]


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
    # The Business's reading is on (``parts.joinable``), so the upload queued
    # the file's read: the route dispatches it, and it reads both files.
    source_id = mutations.receipt_source(tx, document)
    part = {
        "source_id": source_id,
        "connection_id": receipt_id,
        "arrival": UploadIntake.stored(tx).arrival(str(receipt_id), document.created_at),
    }
    parts.link(tx, event, original, part, read_before=False)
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
                (1 if child_read(tx, command.draft_id)
                 else parts.part_pages(tx, row, service.documents.store, settings))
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
            result = _attached(tx, command, key, UUID(connection_id), checked)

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
    """The open record this file is the second part of, by its link."""

    rows = tx.rows(
        "select e.id,e.version from public.business_draft_sources l"
        " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
        " join public.financial_import_events e on e.id=l.draft_id and e.owner_space_id=l.space_id"
        " where l.space_id=%s and e.user_id=%s and s.connection_id=%s and l.receipt_part"
        " and e.state='open'",
        (tx.context.actor.space_id, tx.context.owner_id, connection_id),
    )
    return (
        ExistingDraft(draft_id=rows[0]["id"], version=rows[0]["version"])
        if rows
        else None
    )


#: What a reading leaves on a record besides its facts, on ``business`` and
#: beside it. The reading of both files brings its own, or none.
_READ_LEFT = ("read_purchases", "read_total", "ecf_checks", "dgii_qr", "bill_mark")
_READ_LEFT_BESIDE = ("read_group", PRINTED_PARTIES)


def land(
    tx: ActionTransaction,
    binding: AttachmentPreparationBinding,
    batch: ExtractionBatch,
    draft: DocumentDraft,
) -> Applied:
    """The one reading of both files becomes the record's reading, by the
    projection a newly read file uses. Every value an earlier reading gave is
    replaced, with its checks; a value a person set stays, and so does a type
    a person or the upload named. A read that ends after the files were
    separated lands nowhere."""

    target = current_target(tx, binding.connection_id)
    if target is None:
        raise ActionError("invalid_input", "business_parts_two_files_required")
    event = mutations.event_at(tx, target)
    current = facts_of(event)
    business = event.resolution["business"]
    source_id = mutations.receipt_source(tx, draft)
    named = not business.get("document_type_detected", False) or person_set(current.kind)
    read = mutations.project_read(
        event
        if named
        else replace(
            event,
            resolution={k: v for k, v in event.resolution.items() if k != "business"},
        ),
        None,
        source_id,
        batch,
        # The record's type is the record's: the file names none of its own here.
        draft.model_copy(update={"document_type": None}),
        read_tax_id=lambda: mutations.business_tax_id(tx),
        current=current,
    )
    facts = keep_person_set(mutations.first_read(read.facts, (source_id,)), current)
    require_type_kind(read.document_type, facts)
    event = replace(
        event,
        version=event.version + 1,
        updated_at=datetime.now(timezone.utc),
        resolution={
            **{k: v for k, v in event.resolution.items() if k not in _READ_LEFT_BESIDE},
            "business": {k: v for k, v in business.items() if k not in _READ_LEFT},
        },
    )
    result = mutations.save_revision(
        tx, event, current, facts, (source_id,), binding.actor, None, read.purchases,
        read.total, read.checks, batch.dgii_qr, read.bill_mark,
        document_type=read.document_type, document_type_detected=read.detected,
        printed=read.printed,
    )
    # From here the reading is the record's: its views stop asking the file.
    tx.rows(
        "update public.financial_document_extractions"
        " set pair_read=pair_read||'{\"landed\":true}'::jsonb"
        " where connection_id=%s and user_id=%s",
        (binding.connection_id, tx.context.owner_id),
    )
    return result
