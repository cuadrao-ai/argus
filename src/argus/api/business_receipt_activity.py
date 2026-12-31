"""Canonical receipt activity and person-scoped seen mutations."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable, Mapping, Sequence, TypeVar
from uuid import UUID

from argus.domain.business.actions import parts
from argus.domain.business.actions.listos import linked_standings
from argus.domain.business.bandeja_group import group_of
from argus.domain.business.receipt_activity import (
    SAVED_STATUSES,
    ReceiptActivity,
    acknowledge,
    aggregate_activity,
    awaiting_owner,
    bandeja,
    inbox_counts,
    project_activity,
)
from argus.domain.business.record_origin import UploadIntake, part_display_fields
from argus.domain.business.service import ReceiptRows
from argus.domain.business.transactions import GrantImportStore, reading, transaction
from argus.domain.ingestion.documents.models import DocumentDraft

Also = TypeVar("Also")


def _stamp(draft: dict, view: dict) -> str | None:
    if view["status"] in SAVED_STATUSES:
        return "saved" if draft.get("status") in SAVED_STATUSES else None
    if draft.get("status") not in ("review_ready", "needs_attention") or view.get(
        "preparable"
    ):
        return None
    return str(draft["version"])


def _read_state(draft: DocumentDraft | None) -> dict:
    """What the activity reads of a stored draft."""

    if draft is None:
        return {}
    return {
        "status": draft.status,
        "version": draft.version,
        "updated_at": draft.updated_at,
    }


def project(
    context,
    views: list[dict],
    *,
    acknowledge_id: str | None = None,
    cursor: str | None = None,
    intake: UploadIntake | None = None,
    rows: ReceiptRows | None = None,
    counts_only: bool = False,
) -> list[dict]:
    """Each view with its activity, Bandeja place and seen mark. ``rows``:
    the stored rows of every receipt of the Business when the caller already
    read them."""

    documents = context.service.documents
    store = context.service.imports.store
    person = str(context.scope.actor_id or context.scope.person_id)
    business = str(context.scope.owner.space_id)
    if isinstance(store, GrantImportStore):
        # Marking a receipt seen writes; the list alone only reads.
        opened = transaction if acknowledge_id else reading
        with opened(store.authority, store.context) as tx:
            ids = [UUID(view["id"]) for view in views]
            if rows is None or acknowledge_id:
                states = {
                    str(row["connection_id"]): row
                    for row in tx.rows(
                        "select d.connection_id,d.draft,r.completion_cursor from public.financial_document_extractions d"
                        " join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
                        " left join public.business_receipt_read_states r on r.connection_id=d.connection_id and r.space_id=c.owner_space_id and r.person_id=%s"
                        " where c.owner_space_id=%s and c.user_id=%s and c.id=any(%s)"
                        + (" for update of c,d" if acknowledge_id else ""),
                        (person, business, context.scope.person_id, ids),
                    )
                }
            else:
                cursors = rows.heads.seen if rows.heads is not None else {
                    str(row["connection_id"]): row["completion_cursor"]
                    for row in tx.rows(
                        "select connection_id,completion_cursor from public.business_receipt_read_states"
                        " where space_id=%s and person_id=%s and connection_id=any(%s)",
                        (business, person, ids),
                    )
                }
                states = {
                    view["id"]: {
                        "draft": _read_state(rows.drafts.get(view["id"])),
                        "completion_cursor": cursors.get(view["id"]),
                    }
                    for view in views
                }
            events = rows.events if rows else None
            from argus.api.business_drafts import overlaid

            originals = {row["id"]: row for row in views}
            views, drafts = overlaid(tx, views, intake, events, names=not counts_only)
            part_origins = None if counts_only else _part_origins(originals, drafts)
            # The overlay exposes children only when receipt documents are
            # enabled. Their cursors are separate from the original's seen mark.
            children = {
                view["id"]: view["source_receipt_id"]
                for view in views if "source_receipt_id" in view
            }
            seen = {
                str(row["draft_id"]): row["completion_cursor"]
                for row in tx.rows(
                    "select draft_id,completion_cursor from public.business_receipt_document_read_states"
                    " where space_id=%s and person_id=%s and draft_id=any(%s)",
                    (business, person, [UUID(child) for child in children]),
                )
            } if children else {}
            states.update({
                key: {**states[upload], "completion_cursor": seen.get(key)}
                for key, upload in children.items()
            })
            baseline = tx.rows(
                "select established_at from public.business_receipt_activity_baseline where singleton=true"
            )[0]["established_at"]
            standings = linked_standings(
                tx,
                drafts,
                events,
                [head.draft for head in rows.heads.closed] if rows and rows.heads else (),
                complete=rows.complete if rows else True,
            )
            result = _project(
                views,
                states,
                baseline,
                drafts,
                standings,
                part_origins=part_origins,
                joinable=parts.joinable(
                    tx,
                    {key: standing.facts for key, standing in standings.items()},
                    {key: standing.sender for key, standing in standings.items()},
                ) if not counts_only else None,
            )
            if acknowledge_id:
                chosen = next((view for view in result if view["id"] == acknowledge_id), None)
                if chosen is not None and acknowledge(chosen["activity"], cursor):
                    if acknowledge_id in children:
                        tx.rows(
                            "insert into public.business_receipt_document_read_states"
                            "(space_id,person_id,draft_id,completion_cursor) values (%s,%s,%s,%s)"
                            " on conflict (space_id,person_id,draft_id)"
                            " do update set completion_cursor=excluded.completion_cursor,seen_at=clock_timestamp()",
                            (business, person, acknowledge_id, cursor),
                        )
                    else:
                        tx.rows(
                            "insert into public.business_receipt_read_states"
                            "(space_id,person_id,connection_id,completion_cursor) values (%s,%s,%s,%s)"
                            " on conflict (space_id,person_id,connection_id)"
                            " do update set completion_cursor=excluded.completion_cursor,seen_at=clock_timestamp()",
                            (business, person, acknowledge_id, cursor),
                        )
            return result
    if not hasattr(documents, "receipt_seen"):
        documents.receipt_seen = {}
        documents.receipt_baseline = datetime.now(timezone.utc)
    states = {}
    for view in views:
        draft = documents.store.draft(
            user_id=context.scope.person_id, connection_id=view["id"]
        )
        if draft:
            states[view["id"]] = {
                "draft": _read_state(draft),
                "completion_cursor": documents.receipt_seen.get(
                    (business, person, view["id"])
                ),
            }
    result = _project(views, states, documents.receipt_baseline)
    if acknowledge_id:
        chosen = next(view for view in result if view["id"] == acknowledge_id)
        activity = chosen["activity"]
        if acknowledge(activity, cursor):
            documents.receipt_seen[(business, person, acknowledge_id)] = cursor
    return result


def _part_origins(
    originals: dict[str, dict], drafts: dict[str, list[dict]]
) -> dict[str, list[dict]]:
    joined: dict[str, list[dict]] = {}
    for linked in drafts.values():
        if len(linked) == 1 and linked[0]["joined"]:
            joined.setdefault(str(linked[0]["id"]), []).append(originals[str(linked[0]["connection_id"])])
    projected = {}
    for key, rows in joined.items():
        if len(rows) != 2:
            continue
        ordered = sorted(rows, key=lambda row: (row["received_at"], row["id"]))
        displayed = part_display_fields(ordered, ("channel", "sent_by"))
        projected[key] = [
            {"channel": row["channel"], "sent_by": row["sent_by"], "display_fields": fields}
            for row, fields in zip(ordered, displayed, strict=True)
        ]
    return projected


def _project(views, states, baseline, drafts=None, standings=None, *,
             part_origins: dict[str, list[dict]] | None = None, joinable: set[str] | None = None):
    output = []
    for view in views:
        if view.get("_converted_parent"):
            output.append({
                **view, "activity": ReceiptActivity("inactive", False, None).wire(),
                "bandeja": None, "bandeja_group": None, "join_available": False,
            })
            continue
        canonical = (drafts or {}).get(view["id"], [])
        only = canonical[0] if len(canonical) == 1 else None
        standing = (standings or {}).get(str(only["id"])) if only else None
        if standing and standing.read == "reading":
            # The part being read is a file the list does not show.
            view = {**view, "read_pending": True}
        row = states.get(view["id"], {})
        draft = row.get("draft") or {}
        completed = draft.get("updated_at")
        if isinstance(completed, str):
            completed = datetime.fromisoformat(completed.replace("Z", "+00:00"))
        stamp = _stamp(draft, view)
        if (
            canonical
            and view["status"] in ("review_ready", "needs_attention")
            and not view.get("read_pending")
        ):
            stamp = str(draft["version"])
        if canonical and stamp is not None:
            stamp += ":" + ":".join(f"{row['id']}@{row['version']}" for row in canonical)
            completed = max([completed, *(row["updated_at"] for row in canonical)])
        activity = project_activity(
            view,
            completion=stamp,
            seen=row.get("completion_cursor"),
            baseline=baseline,
            completed_at=completed,
        )
        row = {**view, "activity": activity.wire()}
        if standing and standing.read in ("reading", "held"):
            row["delete_available"] = False
        group = group_of(
            row, standing, accepting=bool(only) and only["state"] == "accepting"
        )
        output.append({
            **row, "bandeja": bandeja(row), "bandeja_group": group,
            "join_available": bool(only and joinable and str(only["id"]) in joinable),
            "part_origins": (part_origins or {}).get(str(only["id"]), ()) if only else (),
        })
    return output


def note_counts(context) -> tuple[int, int, int]:  # noqa: ANN001
    """The Business's saved notes: awaiting review, being accepted, deleted.
    The in-memory app keeps no notes."""

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore):
        return 0, 0, 0
    from argus.domain.business.actions.captures import awaiting_notes, deleted_notes

    with reading(store.authority, store.context) as tx:
        return (*awaiting_notes(tx), deleted_notes(tx))


def inbox(
    context,  # noqa: ANN001
    views: list[dict],
    emails: Sequence[str] | None = None,
    notes: tuple[int, int, int] | None = None,
) -> dict[str, int]:
    """The Bandeja's counts over these receipt views, the Business's saved
    notes awaiting review and the emails that are a row of their own;
    ``emails`` are their standings and ``notes`` the ``note_counts``, each
    read here when not given."""

    from argus.api.email_intake import email_standings

    store = context.service.imports.store
    notes, accepting_notes, eliminated_notes = notes or note_counts(context)
    por_igualar = None
    if isinstance(store, GrantImportStore):
        from argus.domain.business.bank.service import bank_matching_on

        if bank_matching_on():
            from argus.domain.business.bank.movements_store import por_igualar_count

            por_igualar = por_igualar_count(store.authority.pool, store.context)
    if emails is None:
        emails = email_standings(context.scope)
    result = inbox_counts(views, notes, emails, por_igualar, accepting_notes)
    result["bandeja_eliminados_count"] += eliminated_notes
    return result


def unreviewed_days(
    context,  # noqa: ANN001
    views: list[dict],
    receipt_dates: Mapping[str, str] | None = None,
) -> list[tuple[date, str | None]]:
    """The month-close day and currency of every receipt and note draft the
    Bandeja still lists. A receipt with no date in its proposal keeps the date
    its read found (``receipt_dates`` by id) before falling back to arrival;
    its currency is its read's, None while unknown. Notes count by the day they
    arrived, in the currency their review named, None until then."""

    from argus.domain.business.month_close import draft_close_day

    retained = receipt_dates or {}
    days: list[tuple[date, str | None]] = [
        (
            draft_close_day(
                view.get("occurred_on") or retained.get(str(view.get("id"))),
                view["received_at"],
            ),
            view.get("currency") or None,
        )
        for view in views
        if awaiting_owner(view)
    ]
    store = context.service.imports.store
    if isinstance(store, GrantImportStore):
        from argus.domain.business.actions.captures import awaiting_note_arrivals

        with reading(store.authority, store.context) as tx:
            days += [
                (draft_close_day(None, at), currency or None)
                for at, currency in awaiting_note_arrivals(tx)
            ]
    return days


def bandeja_days(context) -> list[tuple[date, str | None]]:  # noqa: ANN001
    """``unreviewed_days`` over every receipt of the working Business, for the
    month close and the export preview alike."""

    from argus.api.business_drafts import summaries_and_read_dates

    return summaries_and_read_dates(
        context, lambda views, dates: unreviewed_days(context, views, dates)
    )


def counts(
    context,  # noqa: ANN001
    views: list[dict],
    notes: tuple[int, int, int] | None = None,
) -> dict:
    """One answer for the sidebar badge, the Bandeja and the Resumen, over
    every receipt of the Business, whichever view the caller reads."""

    from argus.api.email_intake import email_standings

    emails = email_standings(context.scope)
    return {
        **aggregate_activity(views, reading_emails=emails.count("reading")),
        **inbox(context, views, emails, notes),
    }


def receipts_now(context, *, whole: bool = True) -> tuple[list[dict], dict]:  # noqa: ANN001
    """Every receipt of the Business as it stands now, and ``counts`` over
    them, from one read. ``whole`` as ``receipts_and`` takes it."""

    views, found, _ = receipts_and(context, lambda: None, whole=whole)
    return views, found


def receipts_and(
    context, also: Callable[[], Also], *, whole: bool = True,  # noqa: ANN001
    closed_arrivals: bool = False, counts_only: bool = False,
) -> tuple[list[dict], dict, Also]:
    """``receipts_now`` and what ``also`` reads of the same Business, in the
    one read transaction the receipts are read in. Unless ``whole``, the
    views leave out a receipt its one linked draft closed. The counts are
    over every receipt either way."""

    from argus.api.business_drafts import summaries_and

    views, closed, (notes, more) = summaries_and(
        context, lambda: (note_counts(context), also()), whole=whole,
        closed_arrivals=closed_arrivals, counts_only=counts_only,
    )
    return ([*views, *closed] if closed_arrivals else views), counts(context, [*views, *closed], notes), more


def counts_now(context) -> dict:  # noqa: ANN001
    """The counts of the Business as it stands now: what the counts read
    and an action that has moved a row answer with."""

    return receipts_and(context, lambda: None, whole=False, counts_only=True)[1]
