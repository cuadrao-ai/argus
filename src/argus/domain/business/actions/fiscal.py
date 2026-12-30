from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any, NamedTuple, get_args
from uuid import UUID

from argus.domain.business.accepted_dates import reader_date_reason
from argus.domain.business.authority import ActionError
from argus.domain.business.bandeja_group import Repeat
from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
    FiscalReview,
    PurchaseDeclaration,
    SalePaymentForm,
    SuggestedField,
    printed_identifier,
)
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    FiscalFacts,
    Known,
    OwnerDoesNotKnow,
    Unknown,
)
from argus.domain.business.document_type import PURCHASE, SALE
from argus.domain.business.fiscal_identity import document_identity
from argus.domain.ingestion.reconcile.model import ImportEvent, ListedDocument
from argus.domain.ingestion.reconcile.store_postgres import listed_event


def validate_changed_dates(before: DgiiDeclaration | None, after: DgiiDeclaration | None) -> None:
    """Full reviews resubmit saved dates; only changed values are fresh input."""
    if after is None:
        return
    field = "paid_on" if isinstance(after, PurchaseDeclaration) else "withheld_on"
    value = getattr(after, field)
    previous = getattr(before, field, None) if before is not None else None
    if value == previous:
        return
    reason = reader_date_reason(value)
    if reason is not None:
        raise ActionError("invalid_input", reason.code, context={
            "field": field, "min_date": reason.min_date, "today": reason.today,
        })


def _held(fact: Known | Unknown | OwnerDoesNotKnow) -> str | None:
    return fact.value if isinstance(fact, Known) else None


def _money(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def reviewed_fiscal_facts(
    facts: BusinessFacts, review: FiscalReview, source_ids: tuple[UUID, ...], origin: str
) -> BusinessFacts:
    """The fiscal facts after a person's review. A review always carries the
    RNC, the fiscal number and the ITBIS, so only a value that differs from the
    record is written. The others keep their origin, check and sources."""

    current = facts.fiscal or FiscalFacts()
    values = current.model_dump()

    def stated(name: str, value: str | None) -> None:
        values[name] = (
            Known(value=value, origin=origin, verified=False, source_ids=source_ids)
            if value is not None
            else Unknown(origin=origin, source_ids=source_ids)
        ).model_dump()

    typed = review.fiscal
    if printed_identifier(_held(current.rnc)) != typed.rnc:
        stated("rnc", typed.rnc)
    # Readers trim and upper-case a fiscal number but keep its separators, so a
    # stored separator is malformed and a typed clean number is a real change.
    number = _held(current.ecf) or _held(current.ncf)
    if (number and number.strip().upper()) != typed.ncf:
        electronic = typed.ncf is not None and typed.ncf.startswith("E")
        stated("ecf", typed.ncf if electronic else None)
        stated("ncf", None if electronic else typed.ncf)
    if _money(_held(current.itbis)) != _money(typed.itbis):
        stated("itbis", typed.itbis)
    return facts.model_copy(update={"fiscal": FiscalFacts.model_validate(values)})


_DGII = "other.resolution->'business'->'dgii'"
_OVERRIDES = "other.resolution->'business'->'fiscal_overrides'"


def _typed_alone(side: str, pair: str) -> str:
    """SQL: a person typed ``side`` and it alone holds an amount."""

    return (
        f"{_OVERRIDES} @> '[\"{side}\"]'::jsonb"
        f" and coalesce(({_DGII}->>'{side}')::numeric,0)>0"
        f" and coalesce(({_DGII}->>'{pair}')::numeric,0)=0"
    )


#: How the last choice of each answer reads: its value on a saved 606, and the
#: declaration fields whose change dates the choice. A tipo de gasto nobody
#: confirmed is no answer. A side counts only when a person typed its amount
#: (``fiscal_overrides`` holds it) and the other side holds none: an amount
#: that followed the Tipo de gasto, a suggestion or the rest of the net is no
#: choice.
_SALE_BUCKETS = get_args(SalePaymentForm)
_STATED_BUCKETS = tuple(
    f"case when coalesce(({_DGII}->>'{name}')::numeric,0)>0 then '{name}' end"
    for name in _SALE_BUCKETS
)
_SALE_PAYMENT = f"(select case when count(bucket)=1 then min(bucket) end from unnest(array[{','.join(_STATED_BUCKETS)}]) paid(bucket))"

_LAST_CHOICE: dict[SuggestedField, tuple[str, tuple[str, ...]]] = {
    "category": (
        f"case when {_DGII}->>'category_suggested' is distinct from 'true'"
        f" then {_DGII}->>'category' end",
        ("category",),
    ),
    "payment_method": (f"{_DGII}->>'payment_method'", ("payment_method",)),
    "income_type": (f"{_DGII}->>'income_type'", ("income_type",)),
    "sale_payment": (_SALE_PAYMENT, _SALE_BUCKETS),
    "amount_side": (
        f"case when {_typed_alone('services_amount', 'goods_amount')} then 'services'"
        f" when {_typed_alone('goods_amount', 'services_amount')} then 'goods' end",
        ("services_amount", "goods_amount"),
    ),
}


def last_choices(
    tx, draft_id, fields: Sequence[SuggestedField]
) -> dict[SuggestedField, str]:
    """The answer a person last gave for this draft's RNC in this Business,
    for each of ``fields`` that has one, in one statement. The only reader of
    that memory. Nothing stores it: it reaches the 606 only when a person
    writes it on the draft, or for the side when an approval saves the amounts
    it gives."""

    if not fields:
        return {}

    def newest(field: SuggestedField) -> str:
        value, dated_by = _LAST_CHOICE[field]
        form = SALE.form if field in ("income_type", "sale_payment") else PURCHASE.form
        buyer = (
            "" if field == "income_type" else " and other.business_rnc=me.business_rnc"
        )
        changed = " or ".join(
            f"(r.after_dgii->>'{name}') is distinct from (r.before_dgii->>'{name}')"
            for name in dated_by
        )
        return (
            f"(select '{field}' as field,{value} as value"
            " from public.financial_import_events me"
            " join public.financial_import_events other"
            f" on other.owner_space_id=me.owner_space_id{buyer}"
            " left join lateral ("
            "   select r.created_at as chosen_at from public.business_draft_revisions r"
            "   where r.space_id=other.owner_space_id and r.draft_id=other.id"
            f"   and ({changed})"
            "   order by r.version desc limit 1"
            " ) choice on true"
            " where me.id=%s and me.owner_space_id=%s and other.id<>me.id"
            f" and {listed_event('other')} and other.state in ('open','accepting','accepted')"
            f" and {_DGII}->>'form'='{form}'"
            + (" and choice.chosen_at is not null" if field in ("income_type", "sale_payment") else "")
            + f" and {value} is not null"
            " order by choice.chosen_at desc nulls last,other.id limit 1)"
        )

    rows = tx.rows(
        " union all ".join(newest(field) for field in fields),
        (draft_id, tx.context.actor.space_id) * len(fields),
    )
    return {row["field"]: row["value"] for row in rows}


# The database's copy of the rules below: one accepting or accepted sale per
# Business and comprobante, and one accepting or accepted purchase per
# Business, supplier RNC and comprobante. They refuse what two approvals read
# past.
SALE_NCF_INDEX = "financial_import_events_sale_ncf_idx"
PURCHASE_COMPROBANTE_INDEX = "financial_import_events_purchase_comprobante_idx"


def colliding_purchase_record(db, space_id, draft_id) -> str | None:
    """The accepting or accepted purchase that holds this draft's supplier RNC
    and comprobante, read from the generated columns the index is built on."""

    row = db.execute(
        "select other.id::text from public.financial_import_events me"
        " join public.financial_import_events other on other.owner_space_id=me.owner_space_id"
        " and other.business_rnc=me.business_rnc"
        " and other.business_fiscal_number=me.business_fiscal_number"
        " where me.id=%s and me.owner_space_id=%s and other.id<>me.id"
        " and other.state in ('accepting','accepted')"
        " and other.business_kind is distinct from 'income'"
        " order by other.created_at,other.id limit 1",
        (str(draft_id), str(space_id)),
    ).fetchone()
    return row[0] if row else None


def comprobante_identity(facts: Mapping[str, Any]) -> tuple[str, ...] | None:
    """The one comprobante these stored facts are, by the DGII rule: a sale by
    its number, a purchase by supplier RNC and number. None while a part is
    missing."""

    fiscal = facts.get("fiscal") or {}
    number = (fiscal.get("ecf") or {}).get("value") or (fiscal.get("ncf") or {}).get(
        "value"
    )
    identity = document_identity(
        (facts.get("kind") or {}).get("value"),
        (fiscal.get("rnc") or {}).get("value"),
        number,
    )
    if identity is None or identity[0] == "purchase" and identity[1] is None:
        return None
    return identity


#: The stored facts of the event ``e`` that ``comprobante_identity`` reads, as
#: stored and in their stored shape, and none of the rest.
COMPROBANTE_FACTS_SQL = (
    "jsonb_build_object("
    "'kind',jsonb_build_object('value',e.resolution#>'{business,facts,kind,value}'),"
    "'fiscal',jsonb_build_object("
    + ",".join(
        f"'{part}',jsonb_build_object('value',e.resolution#>'{{business,facts,fiscal,{part},value}}')"
        for part in ("rnc", "ecf", "ncf")
    )
    + "))"
)


class Twin(NamedTuple):
    """Another document of the Business that is a draft's comprobante.
    ``recorded``: approval refuses the draft over it, because it is accepting
    or accepted, or a deleted approval still free to restore."""

    id: UUID
    recorded: bool


#: A listed document as ``same_comprobante`` judges it: its id, state,
#: deletion marker and stored facts.
_Document = tuple[UUID, str, Mapping[str, Any] | None, Mapping[str, Any] | None]


def _holding(tx, numbers: list[str]) -> Iterable[_Document]:
    """The Business's listed documents whose stored number is or holds one of
    ``numbers``, oldest first. The stored column is the number whenever it is
    set, so only the rest need their raw text read."""

    holding = [f"%{number}%" for number in numbers]
    rows = tx.rows(
        "select id,state,resolution->'deleted' as deleted,"
        "resolution->'business'->'facts' as facts"
        " from public.financial_import_events where owner_space_id=%s"
        f" and {listed_event()}"
        " and case when business_fiscal_number is not null"
        " then business_fiscal_number=any(%s)"
        " else resolution->'business'->'facts'->'fiscal' is not null"
        " and (upper(resolution#>>'{business,facts,fiscal,ecf,value}') like any(%s)"
        " or upper(resolution#>>'{business,facts,fiscal,ncf,value}') like any(%s)) end"
        " order by created_at,id",
        (tx.context.actor.space_id, numbers, holding, holding),
    )
    return ((row["id"], row["state"], row["deleted"], row["facts"]) for row in rows)


def _keeps_comprobante(state: str, deleted: Mapping[str, Any] | None) -> bool:
    """A document holds its comprobante while it is open, accepting or
    accepted, and a deleted one only if it was accepted and can be restored."""

    from argus.domain.business.contracts.deletion import deletion

    marker = deletion(state, {"deleted": deleted})
    return state != "dismissed" or (
        marker is not None
        and marker.previous_state.state == "accepted"
        and marker.can_restore()
    )


def same_comprobante(
    tx,
    drafts: Mapping[str, Mapping[str, Any]],
    every: Iterable[ListedDocument] | None = None,
) -> dict[str, tuple[Twin, ...]]:
    """For each draft, by id, the other documents of this Business that are
    its comprobante, oldest first: open, recorded, or deleted and still
    restorable. ``drafts`` maps each id to its stored facts. ``every``: the
    Business's listed documents, oldest first, when the caller already read
    them. Approval refuses a recorded twin, and readiness and the duplicate
    review hold back the same pairs: all read this."""

    wanted: dict[tuple[str, ...], list[str]] = {}
    for draft_id, facts in drafts.items():
        identity = comprobante_identity(facts)
        if identity is not None:
            wanted.setdefault(identity, []).append(draft_id)
    if not wanted:
        return {}
    documents: Iterable[_Document] = (
        _holding(tx, sorted({identity[-1] for identity in wanted}))
        if every is None
        else (
            (UUID(document.id), document.state, document.deleted, document.facts)
            for document in every
        )
    )
    found: dict[str, tuple[Twin, ...]] = {}
    for key, state, deleted, facts in documents:
        others = [
            draft_id
            for draft_id in wanted.get(comprobante_identity(facts or {}), ())
            if draft_id != str(key)
        ]
        if others and _keeps_comprobante(state, deleted):
            for draft_id in others:
                found[draft_id] = (*found.get(draft_id, ()), Twin(key, state != "open"))
    return found


def repeated_comprobantes(
    tx, events: Iterable[ImportEvent], every: Iterable[ListedDocument] | None = None
) -> dict[UUID, tuple[Twin, ...]]:
    """For each draft, the other documents that are its comprobante, found
    among ``every`` as ``same_comprobante`` reads it. Only one can be approved,
    so a stored different-purchases answer settles none of these pairs."""

    drafts = {
        event.id: event.resolution["business"]["facts"]
        for event in events
        if "business" in event.resolution
    }
    return {
        UUID(draft_id): twins
        for draft_id, twins in same_comprobante(tx, drafts, every).items()
    }


def repeat(twins: Iterable[Twin]) -> Repeat | None:
    """How a draft repeats its twins, as the Listos rule reads it."""

    recorded = [twin.recorded for twin in twins]
    if not recorded:
        return None
    return "recorded" if any(recorded) else "open"


def require_distinct_fiscal_document(tx, event, facts: BusinessFacts) -> None:
    stored = facts.model_dump(mode="json")
    identity = comprobante_identity(stored)
    recorded = [
        twin.id
        for twin in same_comprobante(tx, {event.id: stored}).get(event.id, ())
        if twin.recorded
    ]
    if identity is None or not recorded:
        return
    if identity[0] == "sale":
        raise ActionError("invalid_input", "fiscal_duplicate_document")
    raise ActionError(
        "invalid_input", "duplicate_comprobante", existing_record_id=recorded[0]
    )


def refund_reference(event):
    declaration = BusinessResolution.model_validate(event.resolution["business"]).dgii
    if (
        not isinstance(declaration, PurchaseDeclaration)
        or not declaration.actual_refund
        or declaration.purchase_activity_id is None
    ):
        raise ActionError("invalid_input", "fiscal_credit_settlement_required")
    return str(declaration.purchase_activity_id)
