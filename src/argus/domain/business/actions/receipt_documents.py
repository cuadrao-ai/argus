"""The existing draft transaction creates one draft per selected document."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from functools import cache
from uuid import UUID

from argus.domain.business import receipt_documents as evidence
from argus.domain.business.actions import mutations, plans, sources
from argus.domain.business.actions.duplicate_resolution import attachment_signatures
from argus.domain.business.authority import ActionContext, ActionError, BusinessAuthority
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.parts import PartChange
from argus.domain.business.contracts.receipt_documents import (
    CreatedReceiptDocuments,
    CreateReceiptDocumentsCommand,
)
from argus.domain.business.duplicates import flag_created_duplicates
from argus.domain.business.transactions import ActionTransaction, transaction
from argus.domain.ingestion.documents.models import ReceiptDocumentEvidence
from argus.domain.ingestion.reconcile.model import EventNotFound


def create(
    authority: BusinessAuthority,
    context: ActionContext,
    command: CreateReceiptDocumentsCommand,
    key: str,
) -> CreatedReceiptDocuments:
    with transaction(authority, context, "prepare") as tx:
        if context.actor.actor_kind != "member":
            raise ActionError("permission_denied", "business_human_command_required")
        if saved := plans.receipt(tx, key, command):
            result = plans.replay(saved)
            if not isinstance(result, Applied):
                raise ActionError("invalid_input", "business_action_unsettled")
            return CreatedReceiptDocuments(draft_ids=result.draft_ids)

        source = evidence.parent_source(tx, command.draft_id)
        if source is None:
            raise ActionError("not_found", "business_record_not_found")
        try:
            parent = tx.imports.event(str(command.draft_id))
        except EventNotFound:
            raise ActionError("not_found", "business_record_not_found") from None
        if parent.version != command.version:
            raise ActionError("stale_version", "stale_version")
        made = evidence.creations(tx, parent.id)
        documents = source.read.receipt_documents
        if not evidence.create_available(
            tx, parent.id, source,
            open_parent=parent.state == "open", remaining=len(made) < len(documents),
        ):
            raise ActionError("invalid_input", "business_draft_not_open")
        if any(index in made or index > len(documents) for index in command.document_indexes):
            raise ActionError("invalid_input", "business_draft_not_open")

        plans.start_receipt(tx, key, command)
        now = datetime.now(timezone.utc)
        @cache
        def read_tax_id() -> str | None:
            return mutations.business_tax_id(tx)

        source_proof = sources.prove_attachment(tx, (source.source_id,))
        children = []
        for index in command.document_indexes:
            child = _project(tx, source, documents[index - 1], now, read_tax_id, source_proof)
            evidence.link(tx, parent.id, index, child)
            children.append(child)
        flag_created_duplicates(
            tx.imports, list(map(str, children)), lambda ids: attachment_signatures(tx, ids)
        )
        tx.imports.put_event(replace(parent, updated_at=now, version=parent.version + 1))
        plans.finish_receipt(tx, key, Applied(
            outcome="applied",
            draft_id=parent.id,
            version=parent.version + 1,
            draft_ids=tuple(children),
        ))
        return CreatedReceiptDocuments(draft_ids=tuple(children))


def _project(
    tx: ActionTransaction,
    source: evidence.ReceiptDocumentSource,
    document: ReceiptDocumentEvidence,
    now: datetime,
    read_tax_id: Callable[[], str | None],
    source_proof: sources.AttachmentProof,
) -> UUID:
    event = mutations.new_candidate(tx.context.owner_id, now)
    found = mutations.project_read(
        event, None, source.source_id, evidence.child_batch(document),
        source.document,
        read_tax_id=read_tax_id, selected_document=True,
    )
    actor = tx.authorization.provenance.model_copy(
        update={"actor_kind": "extractor"}
    )
    result = mutations.save_revision(
        tx, event, None, found.facts, (source.source_id,), actor, None,
        found.purchases, found.total, found.checks, document.dgii_qr, found.bill_mark,
        document_type=found.document_type, document_type_detected=found.detected, source_proof=source_proof,
        part_change=PartChange(
            action="document_created",
            other_receipt_id=source.document.connection_id,
        ),
        printed=found.printed,
    )
    assert result.draft_id is not None
    return result.draft_id
