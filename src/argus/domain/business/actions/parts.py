"""Join two files as one receipt and separate them again.

The link row (``business_draft_sources.receipt_part``) owns which two files
make a record's document. A joined file is read once together with the other
one (``financial_document_extractions.pair_read``), and that reading is the
record's. Each file keeps its own reading, and the link keeps what the record
was before the join, so separating puts both back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from argus.domain.business import receipt_documents
from argus.domain.business.actions import plans
from argus.domain.business.actions.facts import facts_of
from argus.domain.business.annotations import OWN_SOURCE_SQL, save_annotation
from argus.domain.business.authority import (
    ActionContext,
    ActionError,
    Authorization,
    BusinessAuthority,
)
from argus.domain.business.config import (
    business_receipt_documents_enabled,
    business_receipt_parts_enabled,
)
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.facts import BusinessFacts
from argus.domain.business.contracts.parts import (
    PART_MEDIA_TYPES,
    JoinPartsCommand,
    PartChange,
    SeparatePartsCommand,
)
from argus.domain.business.duplicates import flag_receipt_duplicates
from argus.domain.business.fact_blockers import refund_shaped
from argus.domain.business.receipt_consent import BusinessReceiptConsentStore
from argus.domain.business.record_origin import UploadIntake
from argus.domain.business.transactions import ActionTransaction, transaction
from argus.domain.ingestion.documents.config import (
    DocumentExtractionSettings,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.failures import repeats
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
    several_receipts,
)
from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
from argus.domain.ingestion.documents.preparation import require_page_limit, source_pages
from argus.domain.ingestion.documents.store import DocumentStore
from argus.domain.ingestion.email_intake.sender_policy import sender_refusal
from argus.domain.ingestion.email_intake.store import email_draft_standings
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_record(tx: ActionTransaction, draft_id: UUID) -> ImportEvent:
    try:
        event = tx.imports.event(str(draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    if "business" not in event.resolution:
        raise ActionError("not_found", "business_record_not_found")
    if event.state != "open":
        raise ActionError("invalid_input", "business_parts_record_not_open")
    return event


def require_pair(parts: Sequence[bool]) -> None:
    if len(parts) != 2 or not any(parts):
        raise ActionError("invalid_input", "business_parts_two_files_required")


def require_part_member(authorization: Authorization) -> None:
    authorization.require("prepare")
    if authorization.context.actor.actor_kind != "member":
        raise ActionError("permission_denied", "business_human_command_required")


def _member(tx: ActionTransaction) -> bool:
    if not business_receipt_parts_enabled():
        return False
    try:
        require_part_member(tx.authorization)
    except ActionError:
        return False
    return True


def reading_on(tx: ActionTransaction) -> bool:
    return BusinessReceiptConsentStore().enabled_under(tx.connection, tx.authorization)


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


def _alone(tx: ActionTransaction, ids: Sequence[UUID], *, adding: bool) -> set[UUID]:
    """The records whose document is one stored file of their own that can be
    read with another: a PDF or a photo, with no read running on it, whose
    last read did not end on a code no later read changes."""

    enabled = business_receipt_documents_enabled()
    family_columns = (
        " d.batch->'receipt_count' as receipt_count,f.child_draft_id is not null as receipt_document,"
        if enabled else ""
    )
    family_join = (
        " left join public.business_receipt_documents f"
        " on f.child_draft_id=l.draft_id and f.space_id=l.space_id" if enabled else ""
    )
    keep = (
        " and not argus_private.business_receipt_document_siblings("
        "l.space_id,s.connection_id,l.draft_id,o.draft_id)"
        if enabled and adding else ""
    )
    found: dict[UUID, list[dict]] = {}
    for row in tx.rows(
        "select l.draft_id,l.receipt_part,d.draft," + family_columns +
        " exists(select 1 from public.business_draft_sources o where o.space_id=l.space_id"
        " and o.source_id=l.source_id and o.draft_id<>l.draft_id" + keep + ") as shared"
        + _FROM_FILES + family_join + " where l.draft_id=any(%s) and" + _SCOPED_FILES,
        (list(ids), tx.context.actor.space_id, tx.context.owner_id),
    ):
        found.setdefault(row["draft_id"], []).append(row)
    eligible = {
        draft_id: row for draft_id, (row, *others) in found.items()
        if not others
        and not row["receipt_part"]
        and not row["shared"]
        and row["draft"]["media_type"] in PART_MEDIA_TYPES
        and row["draft"].get("source_available")
        and row["draft"]["status"] in ("saved", "review_ready", "needs_attention")
        and not repeats(row["draft"].get("error_code"))
    }
    children = receipt_documents.child_reads(
        tx, [key for key, row in eligible.items() if row.get("receipt_document")]
    ) if adding else {}
    return {
        key for key, row in eligible.items()
        if (
            str(key) in children and children[str(key)].evidence.area is not None
            if row.get("receipt_document") else not several_receipts(row.get("receipt_count"))
        )
    }


def joinable(
    tx: ActionTransaction,
    facts: Mapping[str, BusinessFacts],
    senders: Mapping[str, str | None] | None = None,
    *, adding: bool = False,
) -> set[str]:
    """The records a person may join to another file, of the open records
    whose facts are given. The one rule: the list, the record view and both
    commands read it, and the web only renders the answer. ``senders``: each
    record's ``email_draft_standings``, when the caller read them already.

    The switch is on, a person who may prepare asks, and the Business's
    reading is on. The record has one file of its own (``_alone``), it is no
    credit note, and no sender that nobody verified sent it. What the file's
    read left does not count."""

    if not facts or not _member(tx) or not reading_on(tx):
        return set()
    alone = _alone(tx, [UUID(key) for key in facts], adding=adding)
    wanted = [
        key
        for key, record in facts.items()
        if UUID(key) in alone and not refund_shaped(record)
    ]
    if senders is None:
        senders = email_draft_standings(
            tx.connection, str(tx.context.actor.space_id), wanted, hold=not tx.read_only
        )
    return {key for key in wanted if sender_refusal(senders[key]) is None}


def require_joinable(
    tx: ActionTransaction, events: Sequence[ImportEvent], *, adding: bool = False,
) -> None:
    allowed = joinable(tx, {event.id: facts_of(event) for event in events}, adding=adding)
    if any(event.id not in allowed for event in events):
        raise ActionError("invalid_input", "business_parts_unavailable")


def separable(tx: ActionTransaction, state: str, shape: Sequence[bool]) -> bool:
    return _member(tx) and state == "open" and len(shape) == 2 and any(shape)


def may_read_again(tx: ActionTransaction, state: str) -> bool:
    """Whether this person may ask again for the read of a record's two files."""

    return _member(tx) and state == "open" and reading_on(tx)


def files(tx: ActionTransaction, draft_id: str) -> list[dict]:
    """The record's original files in page order. Supporting files are never parts."""
    rows = tx.rows(
        "select l.source_id,l.receipt_part,l.part_restore,s.connection_id,d.draft,"
        "d.batch->'metadata'->'pages' as pages,d.pair_read - 'batch' as pair_read"
        + _FROM_FILES
        + " where l.draft_id=%s and" + _SCOPED_FILES,
        (draft_id, tx.context.actor.space_id, tx.context.owner_id),
    )
    intake = UploadIntake.stored(tx)
    for row in rows:
        draft = DocumentDraft.model_validate(row["draft"])
        row["arrival"] = intake.arrival(str(row["connection_id"]), draft.created_at)
    return sorted(rows, key=_page_order)


def _page_order(row: dict) -> tuple:
    return row["arrival"], row["connection_id"]


def part_pages(
    tx: ActionTransaction,
    row: dict,
    store: DocumentStore,
    settings: DocumentExtractionSettings,
) -> int:
    count = row["pages"]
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


def link(
    tx: ActionTransaction,
    kept: ImportEvent,
    own: dict,
    part: dict,
    *,
    read_before: bool,
) -> None:
    """Make ``part`` the second file of ``kept`` and ask for the one read of
    both. The link keeps the record as it is now, for Separar. ``read_before``:
    the file had a read of its own, whose standing its ``pair_read`` keeps
    while the draft follows the read of both; a file added just now has none,
    and its draft is still the upload's to write."""

    tx.rows(
        "insert into public.business_draft_sources"
        "(space_id,draft_id,source_id,receipt_part,part_restore)"
        " values (%s,%s,%s,true,%s)",
        (
            tx.context.actor.space_id,
            kept.id,
            part["source_id"],
            Jsonb(
                {
                    "resolution": kept.resolution,
                    "anchor_on": kept.anchor_on.isoformat() if kept.anchor_on else None,
                    "attention": kept.attention,
                    "attention_detail": kept.attention_detail,
                    "possible_duplicates": list(kept.possible_duplicates),
                }
            ),
        ),
    )
    changes: dict[str, Jsonb] = {}
    standing = None
    if read_before:
        draft = DocumentDraft.model_validate(part["draft"])
        standing = {"status": draft.status, "error_code": draft.error_code}
        changes["draft"] = Jsonb(
            draft.model_copy(
                update={
                    "status": "saved",
                    "error_code": None,
                    "version": draft.version + 1,
                    "updated_at": _now(),
                }
            ).model_dump(mode="json")
        )
    changes["pair_read"] = Jsonb(
        {
            "id": str(uuid4()),
            "other": str(own["connection_id"]),
            "leads": _page_order(part) < _page_order(own),
            "own": standing,
        }
    )
    tx.rows(
        "update public.financial_document_extractions set "
        + ",".join(f"{column}=%s" for column in changes)
        + " where connection_id=%s and user_id=%s",
        (*changes.values(), part["connection_id"], tx.context.owner_id),
    )


def _unlink(tx: ActionTransaction, draft_id: str, source_id: UUID) -> None:
    tx.rows(
        "delete from public.business_draft_sources"
        " where space_id=%s and draft_id=%s and source_id=%s",
        (tx.context.actor.space_id, draft_id, source_id),
    )


def _hand_edits(tx: ActionTransaction, draft_id: UUID | str, *, since_link: bool) -> bool:
    return bool(
        tx.rows(
            "select 1 from public.business_draft_revisions r where space_id=%s and draft_id=%s"
            " and actor->>'actor_kind'='member' and part_change is null"
            " and (before_facts is distinct from after_facts or before_dgii is distinct from after_dgii"
            " or before_due_on is distinct from after_due_on or before_document_type is distinct from after_document_type"
            " or before_current_note is distinct from after_current_note)"
            + (
                " and version > (select max(version) from public.business_draft_revisions"
                " where space_id=r.space_id and draft_id=r.draft_id"
                " and part_change->>'action' in ('joined','added'))"
                if since_link
                else ""
            )
            + " limit 1",
            (tx.context.actor.space_id, draft_id),
        )
    )


def hand_edits_since_link(tx: ActionTransaction, draft_id: UUID | str) -> bool:
    return _hand_edits(tx, draft_id, since_link=True)


def _join(
    tx: ActionTransaction, command: JoinPartsCommand, store: DocumentStore
) -> tuple[Applied, UUID]:
    if len(command.draft_ids) != 2 or len(set(command.draft_ids)) != 2:
        raise ActionError("invalid_input", "business_parts_two_distinct_required")
    events = [open_record(tx, key) for key in command.draft_ids]
    require_joinable(tx, events)
    pairs = [(files(tx, event.id)[0], event) for event in events]
    settings = load_document_extraction_settings()
    require_page_limit(
        sum(part_pages(tx, row, store, settings) for row, _ in pairs), settings
    )
    pairs.sort(key=lambda pair: _page_order(pair[0]))
    # The record a person edited is the one kept; else the earlier upload.
    if _hand_edits(tx, pairs[1][1].id, since_link=False) and not _hand_edits(
        tx, pairs[0][1].id, since_link=False
    ):
        pairs.reverse()
    (own, kept), (part, retired) = pairs
    # The retired record keeps its own facts and revisions; the join only marks it.
    retired = save_annotation(
        tx,
        replace(retired, resolution={**retired.resolution, "joined_into": kept.id}),
        part_change=PartChange(action="joined", other_receipt_id=own["connection_id"]),
    )
    _unlink(tx, retired.id, part["source_id"])
    link(tx, kept, own, part, read_before=True)
    kept = save_annotation(
        tx,
        kept,
        source_ids=(part["source_id"],),
        part_change=PartChange(action="joined", other_receipt_id=part["connection_id"]),
    )
    return (
        Applied(outcome="applied", draft_id=kept.id, version=kept.version),
        part["connection_id"],
    )


def _restore(
    tx: ActionTransaction, kept: ImportEvent, saved: dict, change: PartChange
) -> ImportEvent:
    """Put the kept record back exactly as the link saved it at the join."""

    before, was = facts_of(kept), kept.resolution["business"]
    event = replace(
        kept,
        resolution=saved["resolution"],
        anchor_on=date.fromisoformat(saved["anchor_on"]) if saved["anchor_on"] else None,
        attention=saved["attention"],
        attention_detail=saved["attention_detail"],
        possible_duplicates=tuple(saved["possible_duplicates"]),
        version=kept.version + 1,
        updated_at=_now(),
    )
    tx.imports.put_event(event)
    now = event.resolution["business"]
    tx.rows(
        "insert into public.business_draft_revisions"
        " (space_id,draft_id,version,actor,before_facts,after_facts,source_ids,"
        "before_dgii,after_dgii,before_due_on,after_due_on,"
        "before_document_type,after_document_type,part_change)"
        " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            tx.context.actor.space_id,
            event.id,
            event.version,
            Jsonb(tx.authorization.provenance.model_dump(mode="json")),
            Jsonb(before.model_dump(mode="json")),
            Jsonb(facts_of(event).model_dump(mode="json")),
            [],
            Jsonb(was["dgii"]) if was.get("dgii") else None,
            Jsonb(now["dgii"]) if now.get("dgii") else None,
            was.get("due_on"),
            now.get("due_on"),
            was.get("document_type", "recibo"),
            now.get("document_type", "recibo"),
            Jsonb(change.model_dump(mode="json")),
        ),
    )
    return event


def separate(tx: ActionTransaction, kept: ImportEvent) -> tuple[Applied, UUID | None]:
    """Both documents come back as they were before the join. The second value
    is a file added with «Agregar otra parte»: it has no read of its own yet,
    so it becomes its own document and is read now, like any new upload."""

    rows = files(tx, kept.id)
    require_pair([row["receipt_part"] for row in rows])
    own = next(row for row in rows if not row["receipt_part"])
    part = next(row for row in rows if row["receipt_part"])
    lost = hand_edits_since_link(tx, kept.id)
    _unlink(tx, kept.id, part["source_id"])
    draft = DocumentDraft.model_validate(part["draft"])
    standing = part["pair_read"]["own"]
    tx.rows(
        "update public.financial_document_extractions set pair_read=null,draft=%s"
        " where connection_id=%s and user_id=%s",
        (
            Jsonb(
                draft.model_copy(
                    update={
                        "status": standing["status"] if standing else "saved",
                        "error_code": standing["error_code"] if standing else None,
                        # A read of both files still running finds the file moved.
                        "version": draft.version + 1,
                        "updated_at": _now(),
                    }
                ).model_dump(mode="json")
            ),
            part["connection_id"],
            tx.context.owner_id,
        ),
    )
    retired = tx.imports.joined_part_of(kept.id)
    if retired is not None:
        tx.rows(
            "insert into public.business_draft_sources(space_id,draft_id,source_id)"
            " values (%s,%s,%s)",
            (tx.context.actor.space_id, retired.id, part["source_id"]),
        )
        save_annotation(
            tx,
            replace(
                retired,
                resolution={
                    key: value
                    for key, value in retired.resolution.items()
                    if key != "joined_into"
                },
            ),
            part_change=PartChange(
                action="separated", other_receipt_id=own["connection_id"]
            ),
        )
    event = _restore(
        tx,
        kept,
        part["part_restore"],
        PartChange(
            action="separated",
            other_receipt_id=part["connection_id"],
            hand_edits_lost=lost,
        ),
    )
    # Two records again: each is compared with the records that came since,
    # by the check a landed reading runs. It adds no mark between these two.
    from argus.domain.business.actions.duplicate_resolution import attachment_signature

    for record in (event, retired):
        if record is not None:
            flag_receipt_duplicates(
                tx.imports,
                record.id,
                lambda draft_id: attachment_signature(tx, draft_id),
            )
    return (
        Applied(
            outcome="applied",
            draft_id=event.id,
            version=tx.imports.event(event.id).version,
        ),
        part["connection_id"] if standing is None else None,
    )


def change(
    authority: BusinessAuthority,
    context: ActionContext,
    command: JoinPartsCommand | SeparatePartsCommand,
    key: str,
    *,
    store: DocumentStore,
) -> tuple[Applied, UUID | None]:
    """The second value is the file to read now, when the change left one
    waiting: the joined part, or an added file a separation set free."""

    with transaction(authority, context, "prepare") as tx:
        require_part_member(tx.authorization)
        if saved := plans.receipt(tx, key, command):
            return plans.replay(saved), None
        plans.start_receipt(tx, key, command)
        if isinstance(command, JoinPartsCommand):
            result, read = _join(tx, command, store)
        else:
            result, read = separate(tx, open_record(tx, command.draft_id))
        return plans.finish_receipt(tx, key, result), read
