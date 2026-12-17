"""GET /business/search?q=: the Business's matches in groups, one per kind.

The search index decides which records match, how many there are and their
order. A group shows its first rows only, and their title, Bandeja label and
606 answers come from those facts' owners, read for those rows together: the
number of reads never grows with the number of matches.
"""

from __future__ import annotations

from typing import Any

from argus.api.business import BusinessContext
from argus.api.business_drafts import answers_606, linked_records, search_receipt_facts
from argus.api.email_intake import (
    email_history,
    email_receiving_available,
    readable_sender,
)
from argus.domain.business import search_index
from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.search import parse
from argus.domain.business.search_index import KINDS, Group, Hit, IndexedList, IndexKind
from argus.domain.business.transactions import GrantImportStore, reading
from argus.domain.recording.currency import format_minor_units

GROUP_ROWS = 5
RECORDS = search_index.REGISTROS_KINDS
EMAIL: tuple[IndexKind, ...] = ("email_deliveries", "email_senders")


def _visible(context: BusinessContext) -> tuple[list[IndexKind], str | None]:
    """The kinds this member may find, and the one sender whose deliveries
    they read when they may not read them all. Email is found only while
    receiving is on; its sender rules only by a member who manages."""

    kinds = [kind for kind in KINDS if kind not in EMAIL]
    runtime = email_history()
    if runtime is None or not email_receiving_available():
        return kinds, None
    readable = readable_sender(runtime, context.scope)
    if readable is not None:
        kinds.append("email_deliveries")
    if "manage" in context.scope.permissions:
        kinds.append("email_senders")
    return kinds, (readable or {}).get("sender")


def list_matches(
    context: BusinessContext, q: str, *, place: IndexedList
) -> dict[IndexKind, list[str]]:
    kinds = search_index.LIST_KINDS[place]
    visible, sender = _visible(context) if place == "bandeja" else (kinds, None)
    store = context.service.imports.store
    matches: dict[IndexKind, list[str]] = {kind: [] for kind in kinds}
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            matches.update(
                search_index.matching_ids(
                    tx.connection,
                    context.scope.owner.space_id,
                    q,
                    kinds=[kind for kind in kinds if kind in visible],
                    sender=sender,
                )
            )
    return matches


def _names(tx, space_id: str, found: dict[IndexKind, Group]) -> dict[str, str | None]:  # noqa: ANN001
    """The name each account, email and sender row shows, as stored."""

    ids = {
        kind: [hit.record_id for hit in found[kind].rows] for kind in ("accounts", *EMAIL)
    }
    if not any(ids.values()):
        return {}
    rows = tx.rows(
        "select id::text, nickname as name from public.financial_accounts"
        " where owner_space_id=%s and id=any(%s::uuid[])"
        " union all select id::text, subject from public.business_email_deliveries"
        " where space_id=%s and id=any(%s::uuid[])"
        " union all select id::text, value from public.business_email_senders"
        " where space_id=%s and id=any(%s::uuid[])",
        (
            space_id,
            ids["accounts"],
            space_id,
            ids["email_deliveries"],
            space_id,
            ids["email_senders"],
        ),
    )
    return {row["id"]: row["name"] for row in rows}


def _unnamed_records(context: BusinessContext, ids: list[str]) -> dict[str, str | None]:
    """The note each saved record no draft recorded was entered with: its name."""

    repository = context.service.imports.money.repository
    found = {}
    for activity_id in ids:
        activity = repository.get_activity(
            user_id=context.scope.person_id,
            activity_id=activity_id,
            scope=context.scope.owner,
        )
        found[activity_id] = activity.get("note") if activity else None
    return found


def _amount(hit: Hit) -> str | None:
    if hit.amount is not None:
        return format(hit.amount, "f")
    if hit.amount_minor is not None and hit.currency:
        return format_minor_units(hit.amount_minor, hit.currency)
    return None


def search_groups(
    context: BusinessContext, q: str, *, bandeja_only: bool = False
) -> dict[str, Any]:
    """Each kind with a match, in the index's order: its total and its first
    rows. A Business without the Postgres record store has no index."""

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore):
        return {"groups": []}
    query = parse(q)
    kinds, sender = _visible(context)
    if bandeja_only:
        kinds = [
            kind
            for kind in kinds
            if kind in (*search_index.BANDEJA_KINDS, "email_senders")
        ]
    space_id = str(context.scope.owner.space_id)
    with reading(store.authority, store.context) as tx:
        found = search_index.find(
            tx.connection, space_id, query, limit=GROUP_ROWS, kinds=kinds, sender=sender,
            hide_converted_parent=bandeja_only and business_receipt_documents_enabled(),
        )
        noted = [hit for kind in KINDS for hit in found[kind].rows if hit.note]
        spans = dict(
            zip(
                [hit.record_id for hit in noted],
                search_index.highlights(
                    tx.connection, [hit.note for hit in noted], query.terms
                ),
                strict=True,
            )
        )
        titles = _names(tx, space_id, found)
        records = [hit.record_id for kind in RECORDS for hit in found[kind].rows]
        # A record a draft recorded takes its title from it, through record_title.
        linked = linked_records(tx, records, include_title_source=True)
    titles |= {activity: link.get("merchant") for activity, link in linked.items()}
    titles |= _unnamed_records(context, [id_ for id_ in records if id_ not in linked])
    documents = found["documents"].rows
    views, media_types = search_receipt_facts(
        context,
        {hit.record_id for hit in documents},
        {hit.receipt_id for kind in RECORDS for hit in found[kind].rows if hit.receipt_id},
        document_uploads={hit.receipt_id or hit.record_id for hit in documents},
    )
    titles |= {document_id: view.get("title") for document_id, view in views.items()}
    answers = answers_606(
        context, [*records, *(hit.expense_id for hit in documents if hit.expense_id)]
    )

    def row(kind: IndexKind, hit: Hit) -> dict[str, Any]:
        view = views.get(hit.record_id, {})
        activity = hit.record_id if kind in RECORDS else hit.expense_id
        receipt_id = hit.receipt_id or (hit.record_id if kind == "documents" else None)
        child = kind == "documents" and hit.draft_id == hit.record_id and hit.receipt_id != hit.record_id
        return {
            "id": hit.record_id,
            "kind": kind,
            "title": titles.get(hit.record_id),
            "title_is_file_name": (
                view.get("title_is_file_name", False)
                if kind == "documents"
                else linked.get(hit.record_id, {}).get("title_is_file_name", False)
            ),
            "label": (view.get("bandeja_group") or {}).get("label"),
            "amount": _amount(hit),
            "media_type": media_types.get(receipt_id) if receipt_id else None,
            "currency": hit.currency,
            "date": hit.occurred_on,
            "received_at": hit.received_at,
            "dgii_606": answers.get(activity) if activity else None,
            "note_snippet": {
                "text": hit.note,
                "highlights": [
                    {"start": start, "end": end} for start, end in spans[hit.record_id]
                ],
            }
            if hit.note
            else None,
            "receipt_id": None if child else hit.receipt_id,
            "draft_id": hit.draft_id,
            "expense_id": hit.expense_id,
        }

    return {
        "groups": [
            {
                "kind": kind,
                "total": found[kind].total,
                "rows": [row(kind, hit) for hit in found[kind].rows],
            }
            for kind in KINDS
            if found[kind].total
        ]
    }
