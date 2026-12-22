"""The Bandeja type of a captured document.

A receipt is a purchase. A Venta is an invoice the business has already issued.
A person may name the type when the file is saved. Otherwise the read sets it:
a document the business itself issued is a Venta, unless its number is of a type
the buyer issues, which is a purchase. The type stays editable while the draft
is open. The type gives the printed parties, NCF and ITBIS their
meaning afterwards: the record's counterparty is the side that is not the
Business, and ``counterparty`` is the one rule that picks it.

The type is the one answer to purchase or sale. The kind is never a second
answer: a known kind is always one the type admits. Every reader that places
a record on the 606 or the 607, or under Compras or Ventas, asks ``direction``;
none decides from the kind or from a saved declaration.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger

from argus.domain.business.fiscal_identity import (
    FILER_TAX_ID_LENGTH,
    misread_of,
    ncf_kind,
    normalized_taxpayer_id,
    self_billed,
    taxpayer_id_validity,
)
from argus.domain.business.rnc_registry import UnknownRncRegistry

if TYPE_CHECKING:
    from uuid import UUID

    from argus.domain.business.contracts.checks import DgiiQr
    from argus.domain.business.contracts.facts import (
        ActivityKind,
        BusinessFacts,
        FactOrigin,
    )

DocumentType = Literal["recibo", "venta"]
#: The kinds each type admits, the type's own kind first. A receipt is a
#: purchase: an expense, or a refund of one. A Venta is income.
TYPE_KINDS: dict[DocumentType, tuple[ActivityKind, ...]] = {
    "recibo": ("expense", "refund"),
    "venta": ("income",),
}
#: The type a stated kind names. Any other kind is neither a purchase nor a sale.
TYPE_OF_KIND: dict[str, DocumentType] = {
    kind: document_type for document_type, kinds in TYPE_KINDS.items() for kind in kinds
}


@dataclass(frozen=True)
class Direction:
    """What a type is for the Business: the Registros family and the DGII form."""

    family: Literal["purchase", "sale"]
    form: Literal["606", "607"]


PURCHASE = Direction("purchase", "606")
SALE = Direction("sale", "607")


def direction(document_type: DocumentType | None) -> Direction | None:
    """The one answer to purchase or sale. A receipt is a purchase on the 606;
    a Venta is a sale on the 607. Money with no document is on neither form."""

    if document_type is None:
        return None
    return SALE if document_type == "venta" else PURCHASE


def money_document_type(kind: str) -> DocumentType | None:
    """The type a recorded money row with no draft stands under: the one
    whose kinds include it. None for a transfer or any other movement."""

    return TYPE_OF_KIND.get(kind)


def resolved_document_type(
    named: DocumentType | None,
    issuer_tax_id: str | None,
    business_tax_id: str | None,
    *,
    buyer_tax_id: str | None,
    number: str | None = None,
) -> tuple[DocumentType, bool]:
    """The type a new draft takes, and whether the read chose it. A named type
    wins. A comprobante the buyer issues is a receipt, the read's choice. With
    no Business number nothing tells a sale from a purchase: a receipt marked
    as the read's choice, so the person sees it and may switch it. Otherwise
    the side the Business is on decides: its own number as the issuer is a
    Venta, as the buyer a receipt. A document that shows the Business on
    neither side is a receipt, the read's choice when it shows an issuer and a
    default when it shows none."""

    if named is not None:
        return named, False
    allows = ncf_kind(number)
    if allows is not None and allows.buyer_issued:
        return "recibo", True
    own = normalized_taxpayer_id(business_tax_id)
    if own is None:
        return "recibo", True
    issuer = normalized_taxpayer_id(issuer_tax_id)
    if issuer == own:
        return "venta", True
    if normalized_taxpayer_id(buyer_tax_id) == own:
        return "recibo", True
    return "recibo", issuer is not None


def issuer_tax_id(qr: DgiiQr | None, read_rnc: str | None) -> str | None:
    """The issuer the rule compares: the QR's when the document carries one,
    else the RNC the read found."""

    return qr.rnc_emisor if qr is not None else read_rnc


def buyer_tax_id(qr: DgiiQr | None, read_rnc: str | None) -> str | None:
    """Use the QR's buyer when supplied, otherwise the printed buyer from the read."""

    return (qr.rnc_comprador if qr else None) or read_rnc


Side = Literal["issuer", "buyer", "unknown"]


@dataclass(frozen=True)
class Party:
    """One side of a document: the name and the tax id it prints."""

    name: str | None = None
    tax_id: str | None = None


#: Where an event's ``resolution`` keeps the parties its read printed: beside
#: ``business``, whose contract refuses a field that older code does not know.
PRINTED_PARTIES = "printed_parties"


def with_parties(
    resolution: Mapping[str, Any], printed: tuple[Party, Party]
) -> dict[str, Any]:
    """``resolution`` with the issuer and the buyer one read printed, the pair
    whole. A read that printed neither keeps the pair already there."""

    if printed == (Party(), Party()) and PRINTED_PARTIES in resolution:
        return dict(resolution)
    issuer, buyer = printed
    pair = {"issuer": asdict(issuer), "buyer": asdict(buyer)}
    return {**resolution, PRINTED_PARTIES: pair}


def saved_parties(resolution: Mapping[str, Any]) -> tuple[Party, Party] | None:
    """The issuer and the buyer a read saved, or None: a typed note, a record
    entered by hand and a draft read before they were kept have none."""

    saved = resolution.get(PRINTED_PARTIES)
    return (Party(**saved["issuer"]), Party(**saved["buyer"])) if saved else None


@dataclass(frozen=True)
class Counterparty:
    """The side of the document a record names as its other party, and the
    name printed there. The record's RNC is the one that side carries. The
    QR's is on ``qr_side``, the same side unless it says otherwise."""

    side: Side
    name: str | None
    qr_side: Side | None = None


def counterparty(
    document_type: DocumentType,
    *,
    issuer: Party,
    buyer: Party,
    business_tax_id: str | None,
    number: str | None = None,
    qr: DgiiQr | None = None,
) -> Counterparty:
    """The one rule that picks a record's other party: the side that is not
    the Business. ``issuer`` and ``buyer`` are the printed parties. A receipt
    names its issuer, and ``_seller`` when the buyer issues it. A Venta names
    its buyer, and never the Business itself: when the Business issued it and
    no other buyer is printed, the client is unknown. A Venta that shows the
    Business as issuer nowhere and prints no other buyer names its issuer, as
    a Venta did before the read knew a buyer."""

    own = normalized_taxpayer_id(business_tax_id)
    if document_type != "venta":
        if self_billed(number):
            return _seller(issuer, buyer, qr, own)
        return Counterparty("issuer", issuer.name)
    buyer = Party(buyer.name, buyer_tax_id(qr, buyer.tax_id))
    issuer_id = normalized_taxpayer_id(issuer_tax_id(qr, issuer.tax_id))
    issuer_is_own = own is not None and issuer_id == own
    buyer_is_own = own is not None and normalized_taxpayer_id(buyer.tax_id) == own
    if buyer != Party() and not buyer_is_own:
        logger.info(
            "business_sale_client_counterparty name={} rnc={}",
            buyer.name is not None,
            buyer.tax_id is not None,
        )
        return Counterparty("buyer", buyer.name)
    if issuer_is_own:
        logger.info("business_sale_client_missing buyer_is_business={}", buyer_is_own)
        return Counterparty("buyer", None)
    logger.info("business_sale_client_fallback_issuer buyer_is_business={}", buyer_is_own)
    return Counterparty("issuer", issuer.name)


def _printed_as_us(printed: tuple[Party, Party], own: str | None) -> list[Party]:
    """The printed parties that are the Business: the ones with its number, as
    a read can give it, and its name again with no number."""

    numbered = [p for p in printed if own and misread_of(p.tax_id, own)]
    names = {p.name.casefold() for p in numbered if p.name}
    named = [p for p in printed if p.name and p.name.casefold() in names]
    return numbered + [p for p in named if not p.tax_id]


def _seller(
    issuer: Party, buyer: Party, qr: DgiiQr | None, own: str | None
) -> Counterparty:
    """The seller on a comprobante its buyer issues. The name and the number
    are one party's: a name that nothing ties to the number stays unknown."""

    ours = bool(qr and own and normalized_taxpayer_id(qr.rnc_emisor) == own)
    qr_side: Side = "buyer" if ours else "issuer"
    stated = normalized_taxpayer_id(qr_counterparty_tax_id(qr, qr_side))
    if stated and stated == own:
        return Counterparty("unknown", None)
    printed: dict[Side, Party] = {"issuer": issuer, "buyer": buyer}
    beside = [
        side
        for side, party in printed.items()
        if stated and normalized_taxpayer_id(party.tax_id) == stated
    ]
    us = _printed_as_us((issuer, buyer), own)
    others = [side for side, party in printed.items() if party not in us]
    side: Side = "unknown"
    if len(beside) == 1:
        [side] = beside
    elif len(others) == 1:
        [side] = others
    elif others and not stated:
        # The print alone answers, and neither of its sides is the Business.
        if issuer.tax_id or not ours:
            side = "issuer"
        elif buyer.tax_id:
            side = "buyer"
    return Counterparty(
        side, printed.get(side, Party()).name, qr_side if stated else "unknown"
    )


#: Why a document is not this Business's, or not of the type it is saved under.
SideReason = Literal[
    "made_out_to_other",
    "issued_by_other",
    "looks_like_sale",
    "looks_like_purchase",
    "purchase_only_number",
]


@dataclass(frozen=True)
class SideProblem:
    """``party``: who the document names where the Business should be, for the
    two reasons that say somebody else is there."""

    reason: SideReason
    party: Party | None = None


def side_problem(
    document_type: DocumentType,
    *,
    number: str | None,
    printed: tuple[Party, Party] | None,
    qr: DgiiQr | None,
    business_tax_id: str | None,
) -> SideProblem | None:
    """Whether the Business is on the side its type needs: the buyer of a
    purchase, the issuer of a sale, and the issuer of a purchase on a code the
    buyer issues. It is judged on every read and never saved. The Business is
    on a side when the QR or the print says so, digit for digit. Somebody else
    is only when ``_other_number`` finds one. With no ``printed`` pair the
    print could still say the Business, so no side is judged."""

    allows = ncf_kind(number)
    buyer_issues = allows is not None and allows.buyer_issued
    if buyer_issues and document_type == "venta":
        return SideProblem("purchase_only_number")
    own = normalized_taxpayer_id(business_tax_id)
    if own is None or printed is None:
        return None
    issuer, buyer = printed
    issuers = _side_numbers(qr.rnc_emisor if qr else None, issuer)
    buyers = _side_numbers(qr.rnc_comprador if qr else None, buyer)
    if buyer_issues:
        if own in issuers or (qr is None and own in buyers):
            return None
        tax_id = _other_number(issuers, own)
        # The print can hold the seller as the issuer: a person there means
        # nothing with no QR, and a name counts only beside its own number.
        if tax_id is None or (
            qr is None
            and self_billed(number)
            and len(tax_id) == FILER_TAX_ID_LENGTH["cedula"]
        ):
            return None
        sides = ((issuer, issuers[1]), (buyer, buyers[1]))
        name = next((side.name for side, shown in sides if shown == tax_id), None)
        return SideProblem("issued_by_other", Party(name, tax_id))
    if document_type == "venta":
        if own in issuers:
            return None
        if own in buyers:
            return SideProblem("looks_like_purchase")
        return _somebody_else("issued_by_other", issuer, issuers, printed, own)
    if own in buyers:
        return None
    if own in issuers:
        return SideProblem("looks_like_sale")
    return _somebody_else("made_out_to_other", buyer, buyers, printed, own)


def _side_numbers(qr_number: str | None, printed: Party) -> tuple[str | None, str | None]:
    """The two numbers a document can state for one side, the QR's first."""

    return normalized_taxpayer_id(qr_number), normalized_taxpayer_id(printed.tax_id)


def _other_number(numbers: tuple[str | None, str | None], own: str) -> str | None:
    """The number that puts somebody else on a side: the first to pass its check
    digit. A QR's is exact. A printed one a read can give for ``own`` is not
    somebody else's."""

    stated, shown = numbers
    unlisted = UnknownRncRegistry()
    others = (stated, None if misread_of(shown, own) else shown)
    return next((n for n in others if taxpayer_id_validity(n, unlisted) == "valid"), None)


def _somebody_else(
    reason: SideReason,
    party: Party,
    numbers: tuple[str | None, str | None],
    printed: tuple[Party, Party],
    own: str,
) -> SideProblem | None:
    """Who is on ``party``'s side in the Business's place. The name and the
    number are one party's: a name printed beside another number, or that is
    the Business's, is left out."""

    tax_id = _other_number(numbers, own)
    if tax_id is None:
        return None
    unnumbered = not party.tax_id and party not in _printed_as_us(printed, own)
    named = numbers[1] == tax_id or unnumbered
    return SideProblem(reason, Party(party.name if named else None, tax_id))


def qr_counterparty_tax_id(qr: DgiiQr | None, side: Side) -> str | None:
    """The RNC the QR states for the side the record names."""

    if qr is None or side == "unknown":
        return None
    return qr.rnc_comprador if side == "buyer" else qr.rnc_emisor


def kind_disagrees(document_type: DocumentType, facts: BusinessFacts) -> bool:
    from argus.domain.business.contracts.facts import Known

    kind = facts.kind
    return isinstance(kind, Known) and kind.value not in TYPE_KINDS[document_type]


def kind_follows_type(
    facts: BusinessFacts,
    document_type: DocumentType,
    source_ids: tuple[UUID, ...],
    origin: FactOrigin,
) -> BusinessFacts:
    """The facts with a kind the type admits: the type's own kind in place of
    one it does not. An unknown kind stays unknown: nobody has said yet
    whether the document is a purchase or a sale."""

    if not kind_disagrees(document_type, facts):
        return facts
    expected = TYPE_KINDS[document_type][0]
    logger.info(
        "business_kind_follows_type type={} was={} now={}",
        document_type,
        facts.kind.value,
        expected,
    )
    return _with_kind(facts, expected, source_ids, origin)


def _with_kind(
    facts: BusinessFacts,
    kind: ActivityKind,
    source_ids: tuple[UUID, ...],
    origin: FactOrigin,
) -> BusinessFacts:
    from argus.domain.business.contracts.facts import BusinessFacts

    data = facts.model_dump(mode="json")
    data["kind"] = {
        "state": "known",
        "value": kind,
        "origin": origin,
        "verified": False,
        "source_ids": [str(value) for value in source_ids],
    }
    return BusinessFacts.model_validate(data)


def parse_document_type(value: str | None) -> DocumentType | None:
    """None when the upload names no type: the read decides it."""

    if value is None:
        return None
    if value in ("recibo", "venta"):
        return value
    raise ValueError("document_type_invalid")


def typed_facts(
    facts: BusinessFacts,
    document_type: DocumentType,
    source_ids: tuple[UUID, ...],
    origin: FactOrigin,
    business_tax_id: str | None,
) -> BusinessFacts:
    """The facts with the meaning a type someone set gives them: the type's own
    kind, or the kind as it was when the type admits it. A Venta's RNC is the
    client's: the Business's own number on it is the issuer, so that RNC is not
    known."""

    from argus.domain.business.contracts.facts import BusinessFacts, Known

    if not isinstance(facts.kind, Known) or kind_disagrees(document_type, facts):
        facts = _with_kind(facts, TYPE_KINDS[document_type][0], source_ids, origin)
    data = facts.model_dump(mode="json")
    rnc = (data.get("fiscal") or {}).get("rnc") or {}
    own = normalized_taxpayer_id(business_tax_id)
    if (
        document_type == "venta"
        and own is not None
        and normalized_taxpayer_id(rnc.get("value")) == own
    ):
        data["fiscal"]["rnc"] = {"state": "unknown", "origin": origin}
    return BusinessFacts.model_validate(data)


def require_venta_kind(document_type: str | None, facts: BusinessFacts) -> None:
    """A Venta stays an income document. The capture type owns that kind."""

    from argus.domain.business.contracts.facts import Known

    if document_type != "venta":
        return
    kind = facts.kind
    if not isinstance(kind, Known) or kind.value != "income":
        from argus.domain.business.authority import ActionError

        raise ActionError("invalid_input", "activity_kind_unsupported")


def require_type_kind(document_type: DocumentType, facts: BusinessFacts) -> None:
    """A known kind is one the type admits, and a Venta's kind is known."""

    if kind_disagrees(document_type, facts):
        from argus.domain.business.authority import ActionError

        raise ActionError("invalid_input", "activity_kind_unsupported")
    require_venta_kind(document_type, facts)
