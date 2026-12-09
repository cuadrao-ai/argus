"""Join and separate receipt files, with the existing action ledger and original reads."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID

from argus.domain.business.actions import mutations, plans
from argus.domain.business.actions.facts import facts_of
from argus.domain.business.actions.listos import draft_standings
from argus.domain.business.annotations import OWN_SOURCE_SQL, save_annotation
from argus.domain.business.authority import ActionContext, ActionError, Authorization
from argus.domain.business.bandeja_group import (
    DraftStanding,
    bandeja_label,
    draft_group,
    listo_reason,
)
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.facts import PART_FIELDS, BusinessFacts
from argus.domain.business.contracts.parts import (
    JoinPartsCommand,
    PartChange,
    SeparatePartsCommand,
)
from argus.domain.business.receipt_parts import PartRead, fill_parts
from argus.domain.business.record_origin import UploadIntake
from argus.domain.business.transactions import ActionTransaction, transaction
from argus.domain.ingestion.documents.config import (
    DocumentExtractionSettings,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
    ExtractionBatch,
)
from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
from argus.domain.ingestion.documents.preparation import require_page_limit, source_pages
from argus.domain.ingestion.documents.store import DocumentStore
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent

if TYPE_CHECKING:
    from argus.domain.business.actions.service import BusinessActions


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_record(tx: ActionTransaction, draft_id: UUID) -> ImportEvent:
    try:
        event = tx.imports.event(str(draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    if "business" not in event.resolution:
        raise ActionError("not_found", "business_record_not_found")
    require_open(event.state)
    return event


def require_open(state: str) -> None:
    if state != "open":
        raise ActionError("invalid_input", "business_parts_record_not_open")


def require_one(parts: Sequence[bool]) -> None:
    if len(parts) != 1:
        raise ActionError("invalid_input", "business_parts_one_file_required")


def require_pair(parts: Sequence[bool]) -> None:
    if len(parts) != 2 or not any(parts):
        raise ActionError("invalid_input", "business_parts_two_files_required")


def require_part_member(authorization: Authorization) -> None:
    authorization.require("prepare")
    if authorization.context.actor.actor_kind != "member":
        raise ActionError("permission_denied", "business_human_command_required")


def require_joinable(
    shape: Sequence[bool], standing: DraftStanding | None
) -> None:
    require_one(shape)
    gap = listo_reason(standing) if standing is not None else None
    if standing is None or standing.read != "finished" or (
        bandeja_label(draft_group(gap), gap) != "needs_attention"
    ):
        raise ActionError("invalid_input", "business_parts_read_attention_required")


def available(tx: ActionTransaction, state: str, guard: Callable[[], None]) -> bool:
    try:
        require_part_member(tx.authorization)
        require_open(state)
        guard()
    except ActionError:
        return False
    return True


_FROM_FILES = (
    " from public.business_draft_sources l join public.business_sources s"
    " on s.id=l.source_id and s.space_id=l.space_id"
    " join public.financial_document_extractions d on d.connection_id=s.connection_id"
    " join public.financial_source_connections c on c.id=s.connection_id and c.user_id=d.user_id"
)
_SCOPED_FILES = (
    " l.space_id=%s and c.user_id=%s and c.owner_space_id=l.space_id"
    f" and s.kind='attachment' and {OWN_SOURCE_SQL}"
)


def shapes(tx: ActionTransaction, ids: Sequence[UUID]) -> dict[UUID, list[bool]]:
    """The same originals the commands load, without reads or bytes."""
    answer: dict[UUID, list[bool]] = {}
    if ids:
        for row in tx.rows(
            "select l.draft_id,l.receipt_part" + _FROM_FILES
            + " where l.draft_id=any(%s) and" + _SCOPED_FILES,
            (list(ids), tx.context.actor.space_id, tx.context.owner_id),
        ):
            answer.setdefault(row["draft_id"], []).append(row["receipt_part"])
    return answer


def files(tx: ActionTransaction, draft_id: str) -> list[dict]:
    """The actual original attachments. Supporting files are never parts."""
    rows = tx.rows(
        "select l.source_id,l.receipt_part,s.connection_id,d.draft,d.batch,c.lease_until,original.facts,original.direction"
        + _FROM_FILES
        + " left join lateral (select r.after_facts as facts,r.after_document_type as direction"
        " from public.business_draft_revisions r where r.space_id=s.space_id"
        " and r.actor->>'actor_kind'='extractor' and r.before_facts is null"
        " and r.part_change is null and r.source_ids=array[s.id] order by r.version limit 1) original on true"
        " where l.draft_id=%s and" + _SCOPED_FILES + " order by s.received_at,s.id",
        (draft_id, tx.context.actor.space_id, tx.context.owner_id),
    )
    intake = UploadIntake.stored(tx)
    for row in rows:
        draft = DocumentDraft.model_validate(row["draft"])
        row["arrival"] = intake.arrival(str(row["connection_id"]), draft.created_at)
    return sorted(rows, key=lambda row: (row["arrival"], row["connection_id"]))


def part_pages(
    tx: ActionTransaction,
    row: dict,
    store: DocumentStore,
    settings: DocumentExtractionSettings,
) -> int:
    count = ((row["batch"] or {}).get("metadata") or {}).get("pages")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        return count
    draft = DocumentDraft.model_validate(row["draft"])
    if draft.media_type in ("image/jpeg", "image/png"):
        return 1
    try:
        content = store.source(
            user_id=tx.context.owner_id, connection_id=draft.connection_id
        )
    except SourceStorageUnavailable:
        raise DocumentExtractionError(
            "document_storage_unavailable", retryable=True
        ) from None
    if content is None:
        raise DocumentExtractionError("document_source_unavailable")
    return source_pages(content, draft.media_type, settings)


def own_read(tx: ActionTransaction, row: dict, *, restore: bool) -> PartRead:
    if row["facts"] and row["direction"] is not None:
        return PartRead(BusinessFacts.model_validate(row["facts"]), row["direction"])
    if not row["batch"]:
        return PartRead(BusinessFacts(), None)
    batch = ExtractionBatch.model_validate(row["batch"])
    if restore and mutations.read_refusal(batch):
        return PartRead(BusinessFacts(), None)
    draft = DocumentDraft.model_validate(row["draft"])
    projection = mutations.project_read(
        tx,
        mutations.new_candidate(tx.context.owner_id, draft.created_at),
        None,
        row["source_id"],
        batch,
        draft,
    )
    return PartRead(projection.facts, projection.document_type)


def _move(
    tx: ActionTransaction, row: dict, former: str, destination: str, secondary: bool
) -> None:
    space = tx.context.actor.space_id
    tx.rows(
        "delete from public.business_draft_sources where space_id=%s and draft_id=%s and source_id=%s",
        (space, former, row["source_id"]),
    )
    tx.rows(
        "insert into public.business_draft_sources(space_id,draft_id,source_id,receipt_part)"
        " values (%s,%s,%s,%s)",
        (space, destination, row["source_id"], secondary),
    )


def save_projection(
    tx: ActionTransaction,
    event: ImportEvent,
    rows: list[dict],
    *,
    restore: bool,
    change: PartChange,
) -> Applied:
    before = facts_of(event) if "business" in event.resolution else None
    filled = fill_parts(
        tuple(own_read(tx, row, restore=restore) for row in rows),
        person=None if restore else before,
    )
    old = before.model_dump() if before else {}
    new = filled.facts.model_dump()
    filled_fields = tuple(
        name
        for name in new
        if name in PART_FIELDS
        and new[name]["value"] is not None
        and (old.get(name) or {}).get("value") is None
    ) + tuple(
        name
        for name, fact in (new.get("fiscal") or {}).items()
        if fact["value"] is not None
        and ((old.get("fiscal") or {}).get(name) or {}).get("value") is None
    )
    resolution = {
        k: v
        for k, v in event.resolution.items()
        if k not in {"read_group", "joined_into"}
    }
    if restore:
        resolution.pop("business", None)
        resolution.pop("current_note", None)
        for key in (
            "accepted",
            "approval_receipt",
            "pending_request",
            "accepted_edit_version",
        ):
            resolution.pop(key, None)
    event = replace(
        event,
        resolution=resolution,
        updated_at=_now(),
        version=event.version + (before is not None),
    )
    return mutations.save_revision(
        tx,
        event,
        before,
        filled.facts,
        tuple(row["source_id"] for row in rows),
        tx.authorization.provenance,
        None,
        document_type=filled.document_type,
        document_type_detected=filled.document_type is not None
        and filled.facts.kind.origin not in {"member_set", "owner_stated"},
        part_mismatches=filled.mismatched_fields,
        part_change=change.model_copy(
            update={"filled": filled_fields, "mismatched": filled.mismatched_fields}
        ),
    )


def _join(
    tx: ActionTransaction, command: JoinPartsCommand, store: DocumentStore
) -> Applied:
    if len(command.draft_ids) != 2 or len(set(command.draft_ids)) != 2:
        raise ActionError("invalid_input", "business_parts_two_distinct_required")
    events = [open_record(tx, key) for key in command.draft_ids]
    standings = draft_standings(tx, events, live_siblings=True)
    pairs = []
    for event in events:
        rows = files(tx, event.id)
        require_joinable([row["receipt_part"] for row in rows], standings[event.id])
        pairs.append((rows[0], event))
    settings = load_document_extraction_settings()
    require_page_limit(
        sum(part_pages(tx, row, store, settings) for row, _ in pairs), settings
    )
    (first, kept), (second, retired) = sorted(
        pairs, key=lambda pair: (pair[0]["arrival"], pair[0]["connection_id"])
    )
    # Preserve the retired record's own revisions and facts, not a copy on the kept record.
    retired = save_annotation(
        tx,
        replace(retired, resolution={**retired.resolution, "joined_into": kept.id}),
        part_change=PartChange(action="joined", other_receipt_id=first["connection_id"]),
    )
    _move(tx, second, retired.id, kept.id, True)
    return save_projection(
        tx,
        kept,
        [first, second],
        restore=False,
        change=PartChange(action="joined", other_receipt_id=second["connection_id"]),
    )


def hand_edits_since_link(tx: ActionTransaction, draft_id: UUID | str) -> bool:
    return bool(
        tx.rows(
            "select 1 from public.business_draft_revisions r where space_id=%s and draft_id=%s"
            " and actor->>'actor_kind'='member' and part_change is null"
            " and (before_facts is distinct from after_facts or before_dgii is distinct from after_dgii"
            " or before_due_on is distinct from after_due_on or before_document_type is distinct from after_document_type"
            " or before_current_note is distinct from after_current_note) and version > ("
            "select max(version) from public.business_draft_revisions where space_id=r.space_id"
            " and draft_id=r.draft_id and part_change->>'action' in ('joined','added')) limit 1",
            (tx.context.actor.space_id, draft_id),
        )
    )


def separate(tx: ActionTransaction, kept: ImportEvent) -> tuple[Applied, Applied]:
    rows = files(tx, kept.id)
    require_pair([row["receipt_part"] for row in rows])
    first = next(row for row in rows if not row["receipt_part"])
    second = next(row for row in rows if row["receipt_part"])
    retired = tx.imports.joined_part_of(kept.id)
    lost = hand_edits_since_link(tx, kept.id)
    revived = retired
    if revived is None:
        revived = mutations.new_candidate(kept.user_id, _now())
        tx.imports.put_event(revived)
    _move(tx, second, kept.id, revived.id, False)
    return tuple(
        save_projection(
            tx,
            event,
            [own],
            restore=True,
            change=PartChange(
                action="separated",
                other_receipt_id=other["connection_id"],
                hand_edits_lost=lost,
            ),
        )
        for event, own, other in ((kept, first, second), (revived, second, first))
    )


def change(
    service: BusinessActions,
    context: ActionContext,
    command: JoinPartsCommand | SeparatePartsCommand,
    key: str,
    *,
    store: DocumentStore,
) -> Applied:
    with transaction(service.authority, context, "prepare") as tx:
        require_part_member(tx.authorization)
        if saved := plans.receipt(tx, key, command):
            return plans.replay(saved)
        plans.start_receipt(tx, key, command)
        if isinstance(command, JoinPartsCommand):
            result = _join(tx, command, store)
        else:
            result, _ = separate(tx, open_record(tx, command.draft_id))
        return plans.finish_receipt(tx, key, result)
