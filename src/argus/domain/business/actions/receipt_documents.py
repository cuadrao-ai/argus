"""The existing draft transaction creates one draft per selected document."""

from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

from argus.domain.business import receipt_documents as evidence
from argus.domain.business.actions import mutations, plans
from argus.domain.business.actions.duplicate_resolution import attachment_signature
from argus.domain.business.authority import ActionContext, ActionError, BusinessAuthority
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.parts import PartChange
from argus.domain.business.contracts.receipt_documents import (
    CreatedReceiptDocuments,
    CreateReceiptDocumentsCommand,
)
from argus.domain.business.duplicates import flag_receipt_duplicates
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
        children = []
        for index in command.document_indexes:
            child = _project(tx, source, documents[index - 1], now)
            evidence.link(tx, parent.id, index, child)
            children.append(child)
        for child in children:
            flag_receipt_duplicates(
                tx.imports, str(child), lambda event_id: attachment_signature(tx, event_id)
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
) -> UUID:
    event = mutations.new_candidate(tx.context.owner_id, now)
    found = mutations.project_read(
        tx, event, None, source.source_id, evidence.child_batch(document),
        source.document.model_copy(update={"document_type": None}),
        selected_document=True,
    )
    actor = tx.authorization.provenance.model_copy(
        update={"actor_kind": "extractor"}
    )
    result = mutations.save_revision(
        tx, event, None, found.facts, (source.source_id,), actor, None,
        found.purchases, found.total, found.checks, document.dgii_qr, found.bill_mark,
        document_type=found.document_type, document_type_detected=found.detected,
        part_change=PartChange(
            action="document_created",
            other_receipt_id=source.document.connection_id,
        ),
    )
    assert result.draft_id is not None
    return result.draft_id
