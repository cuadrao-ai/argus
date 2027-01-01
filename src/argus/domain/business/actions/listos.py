"""What the Listos rule reads of open drafts. One read serves the receipt list
and the recheck at approval, so what was listed and what is approved are judged
on the same facts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from typing import Any, NamedTuple
from uuid import UUID

from psycopg.rows import dict_row

from argus.domain.business.actions.document_deletion import reading_uploads
from argus.domain.business.actions.dossier import (
    record_context,
    review_questions,
    workflow_blockers,
)
from argus.domain.business.actions.fiscal import repeat, repeated_comprobantes
from argus.domain.business.actions.mutations import saved_number
from argus.domain.business.actions.refunds import refund_shaped
from argus.domain.business.annotations import OWN_SOURCE_SQL
from argus.domain.business.bandeja_group import (
    READ_HELD,
    DraftStanding,
    ReadState,
    Repeat,
    listo_reason,
    upload_day,
)
from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.dossier import Blocker, ReviewFlag
from argus.domain.business.contracts.facts import BusinessResolution, fiscal_value
from argus.domain.business.document_type import saved_parties, side_problem
from argus.domain.business.fiscal_identity import identity_digits, taxpayer_id_validity
from argus.domain.business.receipt_documents import DOCUMENT_PARENT_COUNT_SQL
from argus.domain.business.receipts import failure_attention, read_attention
from argus.domain.business.record_origin import DraftArrival, first_draft_sources
from argus.domain.business.review_flags import NumberWitness, read_number, review_flags
from argus.domain.business.rnc_registry import (
    RncRegistry,
    UnknownRncRegistry,
    registry_snapshot,
)
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.models import several_receipts
from argus.domain.ingestion.email_intake.store import email_draft_standings
from argus.domain.ingestion.reconcile.model import ImportEvent, ListedDocument


class AttachmentRead(NamedTuple):
    state: ReadState = "none"
    #: The reader's original number (``review_flags.read_number``).
    number: str | None = None
    document_parent: bool = False


def attachment_reads(
    tx: ActionTransaction,
    draft_ids: Sequence[UUID],
    *,
    live_siblings: bool = False,
) -> dict[UUID, AttachmentRead]:
    """A listed draft waits for every original receipt. The worker stamping
    the completed read still holds its lease and needs the settled standing.
    The reader's revisions come in the same statement: only a read attachment
    writes one."""

    enabled = business_receipt_documents_enabled()
    relation = (
        " left join public.business_receipt_documents f on f.child_draft_id=l.draft_id"
        " and f.space_id=l.space_id" if enabled else ""
    )
    evidence = (
        " f.child_draft_id is not null and not l.receipt_part as child,"
        + DOCUMENT_PARENT_COUNT_SQL if enabled else ""
    )
    outside_family = (
        " and not argus_private.business_receipt_document_siblings("
        "l.space_id,s.connection_id,l.draft_id,o.draft_id)" if enabled else ""
    )
    rows = tx.rows(
        "select l.draft_id,l.receipt_part,s.connection_id,d.draft->>'status' as status,"
        " d.draft->>'error_code' as error_code,coalesce(d.pair_read ? 'landed',false) as landed,"
        + evidence + " exists (select 1 from public.business_draft_sources o"
        "   where o.space_id=l.space_id and o.source_id=l.source_id"
        "   and o.draft_id<>l.draft_id" + outside_family + ") as shared,"
        " (select jsonb_agg(jsonb_build_array(r.actor->>'actor_kind',r.after_facts->'fiscal')"
        "   order by r.version) from public.business_draft_revisions r"
        "   where r.space_id=l.space_id and r.draft_id=l.draft_id"
        "   and r.actor->>'actor_kind'='extractor') as revisions"
        " from public.business_draft_sources l"
        " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
        " left join public.financial_document_extractions d on d.connection_id=s.connection_id"
        + relation + " where l.space_id=%s and l.draft_id=any(%s) and s.kind='attachment'"
        f" and {OWN_SOURCE_SQL}",
        (tx.context.actor.space_id, list(draft_ids)),
    )
    found: dict[UUID, list[dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(row["draft_id"], []).append(row)
    reads = {
        draft_id: AttachmentRead(
            _read_state(rows),
            read_number(tuple(pair) for pair in rows[0]["revisions"] or ()),
            len(rows) == 1 and several_receipts(rows[0].get("document_count")),
        )
        for draft_id, rows in found.items()
    }
    if not live_siblings:
        return reads
    siblings = {
        draft_id: {row["connection_id"] for row in rows}
        for draft_id, rows in found.items()
        if len(rows) > 1
    }
    if not siblings:
        return reads
    uploads = tx.rows(
        "select c.id as connection_id,c.lease_until,d.draft"
        " from public.financial_source_connections c"
        " join public.financial_document_extractions d on d.connection_id=c.id and d.user_id=c.user_id"
        " where c.owner_space_id=%s and c.user_id=%s and c.id=any(%s)",
        (
            tx.context.actor.space_id, tx.context.owner_id,
            list(set.union(*siblings.values())),
        ),
    )
    pending = reading_uploads(tx, uploads)
    for draft_id, ids in siblings.items():
        if ids & pending:
            reads[draft_id] = reads[draft_id]._replace(state="reading")
    return reads


def _upload_days(
    tx: ActionTransaction, draft_ids: Sequence[UUID]
) -> dict[UUID, date | None]:
    return {
        draft_id: upload_day(first["received_at"])
        for draft_id, (first, _) in first_draft_sources(tx, draft_ids).items()
    }


def _read_state(attachments: list[dict[str, Any]]) -> ReadState:
    """A read that finished clean on the one attachment this draft owns."""

    if not attachments:
        return "none"
    if len(attachments) == 2 and any(row["receipt_part"] for row in attachments):
        # Two joined files have one read, of both, and the second file's draft holds it.
        part = next(row for row in attachments if row["receipt_part"])
        if any(row["shared"] for row in attachments):
            return "unclear"
        if failure_attention(part["error_code"] or "") in READ_HELD:
            return "held"
        # The read is the record's only once it landed on it.
        return "finished" if part["status"] == "review_ready" and part["landed"] else "unclear"
    if len(attachments) > 1 or attachments[0]["shared"]:
        return "unclear"
    return "finished" if attachments[0].get("child") or attachments[0]["status"] == "review_ready" else "unclear"


def _ecf_failed(resolution: BusinessResolution) -> bool:
    """A check on the e-CF or its QR failed, or the file names an e-CF and the
    record holds another kind of number."""

    verification = resolution.ecf_checks
    if verification is None:
        return False
    return any(check.state == "failed" for check in verification.checks) or (
        verification.encf is not None and fiscal_value(resolution.facts) != "ecf"
    )


def draft_standing(
    tx: ActionTransaction,
    event: ImportEvent,
    resolution: BusinessResolution,
    *,
    blocked: Sequence[Blocker],
    flags: tuple[ReviewFlag, ...],
    read: ReadState,
    repeated: Repeat | None,
    uploaded: date | None,
    every_gap: bool,
    document_parent: bool = False,
) -> DraftStanding:
    standing = _standing(
        event,
        resolution,
        blocked=blocked,
        flags=flags,
        read=read,
        repeated=repeated,
        uploaded=uploaded,
        business_tax_id=tx.context.business_tax_id,
        document_parent=document_parent,
    )
    return _with_senders(tx, {event.id: standing}, every_gap)[event.id]


def _standing(
    event: ImportEvent,
    resolution: BusinessResolution,
    *,
    blocked: Sequence[Blocker],
    flags: tuple[ReviewFlag, ...],
    read: ReadState,
    repeated: Repeat | None,
    uploaded: date | None,
    business_tax_id: str | None,
    document_parent: bool = False,
) -> DraftStanding:
    return DraftStanding(
        draft_id=event.id,
        version=event.version,
        document_type=resolution.document_type,
        facts=resolution.facts,
        read=read,
        read_attention=read_attention(event, document_parent=document_parent).get("attention"),
        credit_note=refund_shaped(resolution.facts),
        ecf_failed=_ecf_failed(resolution),
        repeated=repeated,
        # RULE already reports these missing facts individually.
        blockers=tuple(
            blocker.code
            for blocker in blocked
            if not (
                blocker.code == "fact_required"
                and blocker.field in {"occurred_on", "amount", "currency"}
            )
        ),
        flags=flags,
        uploaded_on=uploaded,
        side=side_problem(
            resolution.document_type,
            number=saved_number(resolution.facts),
            printed=saved_parties(event.resolution),
            qr=resolution.dgii_qr,
            business_tax_id=business_tax_id,
        ),
    )


def _with_senders(
    tx: ActionTransaction, standings: dict[str, DraftStanding], every_gap: bool
) -> dict[str, DraftStanding]:
    """The sender costs the most, so it is read last and only for a draft
    nothing else keeps out: that answers the first reason. ``every_gap`` reads
    it for every draft, for a caller that names every gap."""

    wanted = [
        draft_id
        for draft_id, standing in standings.items()
        if every_gap or listo_reason(standing) is None
    ]
    senders = email_draft_standings(
        tx.connection, str(tx.context.actor.space_id), wanted, hold=not tx.read_only
    )
    return {
        draft_id: replace(standing, sender=senders[draft_id])
        if draft_id in senders
        else standing
        for draft_id, standing in standings.items()
    }


def _registry(tx: ActionTransaction, resolutions: Iterable[BusinessResolution]) -> RncRegistry:
    empty = UnknownRncRegistry()
    numbers = {
        digits for resolution in resolutions
        if resolution.facts.fiscal is not None
        if (digits := identity_digits(resolution.facts.fiscal.rnc.value))
        and taxpayer_id_validity(digits, empty) == "check_digit"
    }
    if not numbers:
        return empty
    with tx.connection.cursor(row_factory=dict_row) as cursor:
        return registry_snapshot(cursor, numbers)


def draft_standings(
    tx: ActionTransaction,
    events: Iterable[ImportEvent],
    *,
    every_gap: bool = False,
    live_siblings: bool = False,
    arrivals: Mapping[UUID, DraftArrival] | None = None,
    pending: Mapping[str, tuple[str, ...]] | None = None,
    every: Iterable[ListedDocument] | None = None,
) -> dict[str, DraftStanding]:
    """The standing of each open Business draft, by id. ``every`` as
    ``same_comprobante`` takes it."""

    drafts = {UUID(event.id): event for event in events if "business" in event.resolution}
    if not drafts:
        return {}
    ids = list(drafts)
    questions = review_questions(tx, ids)
    reads = attachment_reads(tx, ids, live_siblings=live_siblings)
    uploaded = _upload_days(tx, ids) if arrivals is None else {
        key: upload_day(arrival.received_at) for key, arrival in arrivals.items()
    }
    repeated = repeated_comprobantes(tx, drafts.values(), every)
    accounts = record_context(tx).accounts
    resolutions = {
        key: BusinessResolution.model_validate(event.resolution["business"])
        for key, event in drafts.items()
    }
    registry = _registry(tx, resolutions.values())
    if pending is None:
        from argus.domain.business.actions.duplicate_resolution import (
            pending_receipt_duplicates_for,
        )

        pending = pending_receipt_duplicates_for(tx, drafts.values())
    found = {}
    for draft_id, event in drafts.items():
        resolution = resolutions[draft_id]
        facts = resolution.facts
        read = reads.get(draft_id, AttachmentRead())
        blocked, _ = workflow_blockers(
            tx, event, facts, accounts, questions.get(event.id, ()), pending=pending.get(event.id, ())
        )
        found[event.id] = _standing(
            event, resolution,
            blocked=blocked,
            flags=review_flags(
                facts,
                registry,
                declaration=resolution.dgii,
                witness=NumberWitness(qr=resolution.dgii_qr, read=read.number),
            ),
            read=read.state,
            repeated=repeat(repeated.get(draft_id, ())),
            uploaded=uploaded.get(draft_id),
            business_tax_id=tx.context.business_tax_id,
            document_parent=read.document_parent,
        )
    return _with_senders(tx, found, every_gap)


def events_among(
    tx: ActionTransaction,
    states: tuple[str, ...],
    ids: Iterable[str],
    held: Mapping[str, ImportEvent] | None,
) -> list[ImportEvent]:
    """The Business's listed events of ``ids`` in ``states``. ``held``: its
    listed events by id when the caller already read them. Only an event they
    lack is read."""

    wanted = set(ids)
    if held is None:
        return tx.imports.events_of(states, sorted(wanted), [])
    missing = sorted(wanted - held.keys())
    return [
        event for event in held.values() if event.id in wanted and event.state in states
    ] + (tx.imports.events_of(states, missing, []) if missing else [])


def linked_standings(
    tx: ActionTransaction,
    drafts: Mapping[str, list[dict[str, Any]]],
    events: Mapping[str, ImportEvent] | None = None,
    unread: Iterable[ListedDocument] = (),
    *, complete: bool = True,
) -> dict[str, DraftStanding]:
    """The standings of the open drafts these receipt rows link. Each carries
    its sender, which the join check reads. ``events`` as ``events_among``
    takes them. ``unread``: the listed documents ``events`` leave out."""

    wanted = {
        str(row["id"])
        for linked in drafts.values()
        for row in linked
        if row["state"] == "open"
    }
    if not wanted:
        return {}
    found = events_among(tx, ("open",), wanted, events)
    return bandeja_draft_standings(
        tx,
        found,
        {
            row["id"]: row["arrival"]
            for linked in drafts.values() for row in linked if row.get("arrival")
        },
        pending={
            str(row["id"]): row["pending_duplicates"]
            for linked in drafts.values() for row in linked
        },
        # A draft linked after ``events`` were read is a document too.
        every=None if events is None or not complete else sorted(
            {
                **{document.id: document for document in unread},
                **{event.id: event.document for event in (*events.values(), *found)},
            }.values(),
            key=lambda document: (document.created_at, document.id),
        ),
    )


def bandeja_draft_standings(
    tx: ActionTransaction, events: Iterable[ImportEvent], arrivals: Mapping[UUID, DraftArrival],
    *, pending: Mapping[str, tuple[str, ...]], every: Iterable[ListedDocument] | None = None,
) -> dict[str, DraftStanding]:
    """The standing shown by Bandeja and by a parent listing its documents.
    ``every`` as ``draft_standings`` takes it."""

    return draft_standings(
        tx, events, every_gap=True, live_siblings=True, arrivals=arrivals, pending=pending,
        every=every,
    )
