from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from argus.domain.business import analytics as business_analytics
from argus.domain.business.actions import mutations, plans, sources
from argus.domain.business.actions.facts import facts_of, patched_facts
from argus.domain.business.annotations import own_source_sql
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.bandeja_group import note_group
from argus.domain.business.contracts.actions import (
    ActionOutcome,
    Applied,
    CaptureCommand,
    CaptureNote,
)
from argus.domain.business.contracts.deletion import DeletedDocument, deletion
from argus.domain.business.contracts.dossier import MessageSource
from argus.domain.business.contracts.facts import (
    BusinessFactPatch,
    BusinessFacts,
    Known,
)
from argus.domain.business.document_type import resolved_document_type, typed_facts
from argus.domain.business.people import named, named_deletion, people
from argus.domain.business.record_origin import draft_arrivals
from argus.domain.business.sent_by import member_sender
from argus.domain.business.transactions import ActionTransaction, reading, transaction
from argus.domain.ingestion.reconcile.store_postgres import listed_event

if TYPE_CHECKING:
    from argus.domain.business.actions.service import BusinessActions


def _typed_purchase_facts(request: CaptureNote, source_id: UUID) -> BusinessFacts:
    """What the person typed, with no paper to read. Everything else stays
    unknown for a person: no account, no fiscal number, no type of expense."""

    patch = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "expense",
                "amount": request.purchase.amount,
                "occurred_on": request.purchase.occurred_on,
                "counterparty": request.text.strip(),
                "receipt_state": "no_receipt",
            }.items()
        }
    )
    return patched_facts(None, patch, (source_id,), origin="member_set")


def capture(
    service: BusinessActions, context: ActionContext, request: CaptureNote, key: str
) -> ActionOutcome:
    command = CaptureCommand(request=request)
    try:
        with transaction(service.authority, context, "prepare") as tx:
            if context.actor.actor_kind != "member":
                raise ActionError("permission_denied", "business_human_command_required")
            saved = plans.receipt(tx, key, command)
            if saved is not None:
                return plans.replay(saved)
            plans.start_receipt(tx, key, command)
            try:
                with tx.connection.transaction():
                    now = datetime.now(timezone.utc)
                    evidence = MessageSource(
                        id=uuid4(),
                        kind="message",
                        channel="web",
                        received_at=now,
                        text=request.text,
                    )
                    source_id = sources.record_source(
                        tx, f"capture:{context.actor.actor_id}:{key}", evidence
                    )
                    typed = {}
                    if request.draft is None:
                        event = mutations.new_candidate(context.owner_id, now)
                        before = None
                        after = BusinessFacts(
                            currency=Known(value="DOP", origin="default", source_ids=())
                        )
                        # A typed note prints no issuer RNC: the read's rule
                        # names the type. A typed purchase names a receipt.
                        own = mutations.business_tax_id(tx)
                        named = request.document_type
                        if named is None and request.purchase is not None:
                            named = "recibo"
                        document_type, detected = resolved_document_type(
                            named, None, own, buyer_tax_id=None
                        )
                        if request.purchase is not None:
                            after = _typed_purchase_facts(request, source_id)
                        if document_type == "venta":
                            after = typed_facts(
                                after, "venta", (source_id,), "owner_stated", own
                            )
                        typed = {
                            "document_type": document_type,
                            "document_type_detected": detected,
                        }
                    else:
                        event = mutations.event_at(tx, request.draft)
                        before = after = facts_of(event)
                        event = replace(event, version=event.version + 1, updated_at=now)
                    result = mutations.save_revision(
                        tx,
                        event,
                        before,
                        after,
                        (source_id,),
                        tx.authorization.provenance,
                        None,
                        **typed,
                    )
            except ActionError as error:
                result = error.result
            outcome = plans.finish_receipt(tx, key, result)
    except ActionError as error:
        return error.result
    if (
        request.draft is None
        and isinstance(outcome, Applied)
        and outcome.outcome == "applied"
    ):
        business_analytics.document_received(
            channel="note",
            business_id=str(context.actor.space_id),
            user_id=str(context.actor.actor_id),
        )
    return outcome


# A saved note: the message source of a capture_note action's own revision.
_NOTES = (
    " from public.business_action_receipts r"
    " join public.financial_import_events e on e.id::text=r.outcome->>'draft_id'"
    " and e.owner_space_id=r.space_id"
    " join public.business_draft_revisions v on v.draft_id=e.id"
    " and v.space_id=e.owner_space_id and v.version::text=r.outcome->>'version'"
    " join public.business_sources s on s.id=v.source_ids[1] and s.space_id=v.space_id"
    " join public.business_draft_sources l on l.draft_id=e.id"
    " and l.source_id=s.id and l.space_id=s.space_id"
    f" where {listed_event('e')} and r.space_id=%s and e.user_id=%s and r.command->>'action'='capture_note'"
    " and r.outcome->>'outcome' in ('applied','replayed')"
    " and cardinality(v.source_ids)=1 and s.kind='message' and s.channel='web'"
)
# The Bandeja's notes: drafts still awaiting review that no receipt carries.
# A note added to a receipt's record is part of that receipt's row. A
# supporting file is no receipt, so a note that holds one still has its own row.
_WITHOUT_RECEIPT = (
    " and not exists ("
    "   select 1 from public.business_draft_sources l2"
    "   join public.business_sources s2 on s2.id=l2.source_id and s2.space_id=l2.space_id"
    "   where l2.draft_id=e.id and l2.space_id=e.owner_space_id"
    f"   and s2.connection_id is not null and {own_source_sql('s2')})"
)
_AWAITING_WITHOUT_RECEIPT = " and e.state in ('open','accepting')" + _WITHOUT_RECEIPT
_DELETED_NOTES = (
    " from public.financial_import_events e"
    " join public.business_draft_sources l on l.draft_id=e.id and l.space_id=e.owner_space_id"
    " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
    " join lateral (select min(version) as version from public.business_draft_revisions"
    " where draft_id=e.id and space_id=e.owner_space_id and s.id=any(source_ids)) v on true"
    " where e.owner_space_id=%s and e.user_id=%s and s.kind='message'"
    " and e.state='dismissed' and e.resolution ? 'deleted'" + _WITHOUT_RECEIPT
)
# Restrict before counting and paging, including the all-notes view.
_VISIBLE = (
    " and (e.state<>'dismissed' or"
    " ((e.resolution#>>'{deleted,at}')::timestamptz <@ %s) is not true)"
)
# Who typed a deleted note: the actor of the revision that brought its source.
_DELETED_AUTHOR = (
    " (select x.actor->>'actor_id' from public.business_draft_revisions x"
    " where x.draft_id=e.id and x.space_id=e.owner_space_id and x.version=v.version)"
)


def entries(
    service: BusinessActions,
    context: ActionContext,
    *,
    query: str = "",
    limit: int = 20,
    view: str = "all",
    offset: int = 0,
) -> list[dict]:
    return page(service, context, query=query, limit=limit, view=view, offset=offset)[
        "items"
    ]


def page(
    service: BusinessActions,
    context: ActionContext,
    *,
    query: str = "",
    limit: int = 20,
    view: str = "all",
    offset: int = 0,
) -> dict:
    """One page of notes, newest first, and whether more exist past it. Each
    note says how many notes of its draft came before it, counted over the
    draft's notes whatever ``query`` keeps."""

    if "\x00" in query or len(query) > 200 or not 1 <= limit <= 50 or offset < 0:
        raise ActionError("invalid_input", "business_capture_query_invalid")
    with reading(service.authority, context) as tx:
        rows = tx.rows(
            "select * from (select e.id as draft_id,e.version,v.version as revision,"
            " s.id as source_id,s.text_content as text,s.received_at,e.state as review_state,e.resolution,"
            + (_DELETED_AUTHOR if view == "eliminados" else " r.actor_id")
            + " as author,"
            " count(*) over (partition by e.id order by s.received_at,s.id"
            " rows between unbounded preceding and 1 preceding) as earlier_count"
            + (_DELETED_NOTES if view == "eliminados" else _NOTES)
            + (_AWAITING_WITHOUT_RECEIPT if view == "inbox" else "")
            + _VISIBLE
            + ") n where strpos(lower(n.text),lower(%s))>0"
            + (" and n.earlier_count=0" if view == "eliminados" else "")
            + " order by n.received_at desc,n.source_id desc limit %s offset %s",
            (context.actor.space_id, context.owner_id, DeletedDocument.expired_times(), query, limit + 1, offset),
        )
        markers = [deletion(row["review_state"], row.pop("resolution")) for row in rows]
        authors = [row.pop("author") for row in rows]
        found = people(
            tx.connection,
            tx.authorization,
            [*authors, *(marker.actor.actor_id for marker in markers if marker)],
        )
        for row, marker, author in zip(rows, markers, authors, strict=False):
            marker = named_deletion(marker, found)
            row.update(
                sent_by=member_sender(author, named(found, author)) if author else None,
                deleted=marker,
                delete_available=row["review_state"] == "open"
                and "approve" in tx.authorization.capabilities,
                restore_available=marker is not None
                and marker.can_restore()
                and "approve" in tx.authorization.capabilities,
                bandeja_group=note_group(
                    row["review_state"],
                    deleted=marker is not None,
                    draft_id=row["draft_id"],
                    version=row["version"],
                ),
            )
    return {"items": rows[:limit], "has_more": len(rows) > limit}


def awaiting_note_arrivals(tx) -> list[tuple]:  # noqa: ANN001
    """When each note draft the Bandeja still lists first arrived, one per
    draft, with the currency its review named (None while unknown)."""

    rows = tx.rows(
        "select distinct e.id,case when e.resolution #>> '{business,facts,currency,state}'='known'"
        " then e.resolution #>> '{business,facts,currency,value}' end as currency"
        + _NOTES + _AWAITING_WITHOUT_RECEIPT,
        (tx.context.actor.space_id, tx.context.owner_id),
    )
    arrivals = draft_arrivals(tx, [row["id"] for row in rows])
    return [(arrivals[row["id"]].received_at, row["currency"]) for row in rows]


def awaiting_notes(tx) -> tuple[int, int]:  # noqa: ANN001
    """How many drafts the Bandeja's notes stand for, uncapped: the same rows
    ``entries(view="inbox")`` lists, one per draft. Then how many of those are
    being approved now, which ``note_group`` puts in Listos."""

    row = tx.rows(
        "select count(distinct e.id) as drafts,"
        " count(distinct e.id) filter (where e.state='accepting') as accepting"
        + _NOTES
        + _AWAITING_WITHOUT_RECEIPT,
        (tx.context.actor.space_id, tx.context.owner_id),
    )[0]
    return row["drafts"], row["accepting"]


def deleted_notes(tx: ActionTransaction) -> int:
    return tx.rows(
        "select count(distinct e.id) as drafts" + _DELETED_NOTES + _VISIBLE,
        (tx.context.actor.space_id, tx.context.owner_id, DeletedDocument.expired_times()),
    )[0]["drafts"]
