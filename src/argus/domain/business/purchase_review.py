from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from decimal import Context, Decimal, getcontext, localcontext
from typing import get_args

from argus.domain.business.contracts.dgii import (
    MONEY_LIMIT,
    AmountSide,
    DeclarationSuggestions,
    DgiiDeclaration,
    PurchaseDeclaration,
    PurchaseReview,
    SalePayment,
    SalePaymentForm,
    SalePaymentSplit,
    SalesDeclaration,
    SuggestedAnswer,
    amount_or_zero,
    money_text,
    to_cents,
)
from argus.domain.business.contracts.facts import (
    BusinessAccountFunding,
    BusinessFacts,
    Known,
    NetAmount,
    ReceiptLine,
    is_sin_comprobante,
)
from argus.domain.business.dgii_codes import PAYMENT_FORM_BY_ACCOUNT_TYPE
from argus.domain.business.document_type import PURCHASE, SALE, DocumentType, direction
from argus.domain.business.fiscal_identity import (
    counterparty_id_type,
    kept_off_606,
    normalized_ncf,
)

AMOUNT_SIDES = ("services_amount", "goods_amount")


def takes_purchase_declaration(document_type: DocumentType, facts: BusinessFacts) -> bool:
    """Whether a 606 declaration belongs on this record: a purchase with a
    comprobante. The one rule behind the dossier's declaration_editable and
    the review's 606 write."""

    return direction(document_type) is PURCHASE and not is_sin_comprobante(facts)


def kept_off_606_purchase(document_type: DocumentType, facts: BusinessFacts) -> bool:
    """A purchase on a comprobante the 606 never lists (``kept_off_606``): it
    has no 606 answers. The dossier's ``kept_off_606``, Registros'
    ``purchase_606``, the 606 question (``marks.question_606_applies``) and a
    review's 606 answers (``gives_606_answer``) read this."""

    number = _fiscal(facts, "ecf") or _fiscal(facts, "ncf")
    return direction(document_type) is PURCHASE and kept_off_606(number)


#: The 606 answers a person gives on a purchase's Reporte 606 cards: Tipo de
#: gasto, confirmed or not, Forma de pago and Fecha de pago. Tipo de ID
#: follows the RNC, and the server drops a write of it (``SOURCE_OWNED``).
ANSWERS_606 = ("category", "category_suggested", "payment_method", "paid_on")


def _answers_606(declaration: DgiiDeclaration | None) -> tuple:
    purchase = (
        declaration
        if isinstance(declaration, PurchaseDeclaration)
        else apply_purchase(None, PurchaseReview())
    )
    return tuple(getattr(purchase, name) for name in ANSWERS_606)


def gives_606_answer(
    document_type: DocumentType,
    facts: BusinessFacts,
    shown: DgiiDeclaration | None,
    written: DgiiDeclaration | None,
) -> bool:
    """Whether a write gives a 606 answer to a purchase that has none
    (``kept_off_606_purchase``): it changes one from the declaration the
    review showed. A write that sends the shown answers back, as a save of
    the amounts does, gives none. Answers saved before stay stored, and
    nothing reads them."""

    return (
        written is not None
        and kept_off_606_purchase(document_type, facts)
        and _answers_606(written) != _answers_606(shown)
    )


def takes_payment_split(document_type: DocumentType) -> bool:
    """Whether a 607 payment split belongs on this record: a sale. The one
    rule behind the dossier's payment_split_editable and the review's write."""

    return direction(document_type) is SALE


def apply_payment_split(
    current: SalesDeclaration | None, split: SalePaymentSplit
) -> SalesDeclaration:
    data = (
        current.model_dump()
        if current is not None
        else {**dict.fromkeys(SalesDeclaration.model_fields), "form": "607"}
    )
    data.update({name: getattr(split, name) for name in split.model_fields_set})
    return SalesDeclaration.model_validate(data)


def whole_payment(
    current: DgiiDeclaration | None, form: SalePaymentForm, total: str
) -> SalesDeclaration | None:
    """The 607 of a sale paid one way: the whole ``total`` in ``form``'s
    bucket and nothing in the others. None when no bucket holds ``total``
    exactly."""

    amount = Decimal(total)
    held = money_text(amount)
    if not 0 <= amount < MONEY_LIMIT or Decimal(held) != amount:
        return None
    split = {name: held if name == form else None for name in get_args(SalePaymentForm)}
    return apply_payment_split(
        current if isinstance(current, SalesDeclaration) else None,
        SalePaymentSplit(**split),
    )


def _paid_forms(declaration: DgiiDeclaration | None) -> list[str]:
    if not isinstance(declaration, SalesDeclaration):
        return []
    return [
        name
        for name in get_args(SalePaymentForm)
        if amount_or_zero(getattr(declaration, name)) > 0
    ]


def sale_payment(
    document_type: DocumentType, declaration: DgiiDeclaration | None, total: str | None
) -> SalePayment | None:
    """How a sale was paid, as the one pick a review offers: the form whose
    bucket holds the whole ``total``. A split across forms, or one bucket that
    is not the total, is no pick, so any form a person picks is a new one.
    None for a record that takes no payment split."""

    if not takes_payment_split(document_type):
        return None
    paid = _paid_forms(declaration)
    whole = (
        len(paid) == 1
        and total is not None
        and Decimal(getattr(declaration, paid[0])) == Decimal(total)
    )
    return SalePayment(form=paid[0] if whole else None, options=get_args(SalePaymentForm))


def payment_following_total(
    declaration: DgiiDeclaration | None, before: BusinessFacts, after: BusinessFacts
) -> DgiiDeclaration | None:
    """``declaration`` with a sale's one payment form still holding its whole
    total: the bucket that held the old total holds the new one. A split
    across forms, or one that was not the total, stays as a person wrote it."""

    paid = _paid_forms(declaration)
    old, new = before.amount.value, after.amount.value
    if len(paid) != 1 or old is None or new is None or Decimal(old) == Decimal(new):
        return declaration
    if Decimal(getattr(declaration, paid[0])) != Decimal(old):
        return declaration
    return whole_payment(declaration, paid[0], new) or declaration


def apply_purchase(
    current: PurchaseDeclaration | None, review: PurchaseReview
) -> PurchaseDeclaration:
    if current is None:
        data = {name: None for name in PurchaseDeclaration.model_fields}
        data.update(
            form="606",
            actual_refund=False,
            category_suggested=False,
            suggestion_sources={},
        )
    else:
        data = current.model_dump()
    written = review.model_fields_set
    data.update({name: getattr(review, name) for name in written})
    if "category" in written and "category_suggested" not in written:
        data["category_suggested"] = False
    return PurchaseDeclaration.model_validate(data)


def blank_answer(declaration: PurchaseDeclaration | None, field: SuggestedAnswer) -> bool:
    """Whether a 606 answer is still to give: none saved, or a tipo de gasto
    nobody confirmed."""

    if declaration is None:
        return True
    if field == "category":
        return _confirmed_type(declaration) is None
    return declaration.payment_method is None


def take_suggestions(
    current: PurchaseDeclaration | None, suggestions: DeclarationSuggestions
) -> PurchaseDeclaration | None:
    """``current`` with each suggestion saved into its blank answer, as a
    person's choice of it would be, and its source kept beside it. A saved
    answer is never replaced."""

    taken = {
        field: suggestion
        for field in get_args(SuggestedAnswer)
        if (suggestion := getattr(suggestions, field)) is not None
        and blank_answer(current, field)
    }
    if not taken:
        return current
    declared = apply_purchase(
        current,
        PurchaseReview(**{field: suggestion.value for field, suggestion in taken.items()}),
    )
    return declared.model_copy(
        update={
            "suggestion_sources": {
                **declared.suggestion_sources,
                **{field: suggestion.source for field, suggestion in taken.items()},
            }
        }
    )


def shown_answers(
    shown: DgiiDeclaration | None,
    suggestions: DeclarationSuggestions,
    written: DgiiDeclaration | None,
) -> DgiiDeclaration | None:
    """``shown`` with each answer ``written`` gives as the review showed it:
    a suggestion beside its blank answer is that answer, with its source."""

    if not isinstance(shown, PurchaseDeclaration) or not isinstance(written, PurchaseDeclaration):
        return shown
    answered = {
        field: getattr(suggestions, field)
        for field in get_args(SuggestedAnswer)
        if getattr(written, field) is not None
    }
    return take_suggestions(shown, DeclarationSuggestions.model_validate(answered))


def kept_sources(
    stored: DgiiDeclaration | None, declared: DgiiDeclaration | None
) -> DgiiDeclaration | None:
    """``declared`` as a person's write leaves it: a suggestion's source stays
    only beside an answer the write left as it was. Nobody writes a source."""

    if not isinstance(declared, PurchaseDeclaration):
        return declared
    before = stored if isinstance(stored, PurchaseDeclaration) else None
    sources = {
        field: source
        for field, source in (before.suggestion_sources if before else {}).items()
        if getattr(declared, field) == getattr(before, field)
    }
    if sources == declared.suggestion_sources:
        return declared
    return declared.model_copy(update={"suggestion_sources": sources})


def amount_is_derived(
    declared: DgiiDeclaration | None,
    stored: DgiiDeclaration | None,
    derived: bool,
    review: PurchaseReview | None,
) -> bool:
    """Whether the services or goods amount is the server's after a write:
    ``declared`` is what the write sets, ``stored`` what the draft held, and
    ``derived`` whether the server worked that out. A confirmed Tipo de gasto
    with neither amount starts it. An amount a person types ends it, on
    ``review`` or as a change to the declaration, and a typed amount that
    equals the rule's stays typed."""

    current = declared or stored
    if not isinstance(current, PurchaseDeclaration):
        return False
    if review is not None:
        if any(getattr(review, side) is not None for side in AMOUNT_SIDES):
            return False
        if _confirmed_type(current) and _amounts(current) == (None, None):
            return True
    return (
        derived
        and isinstance(stored, PurchaseDeclaration)
        and _amounts(current) == _amounts(stored)
    )


def exact_amount_text(value: Decimal) -> str:
    return format(value, f".{max(2, -value.as_tuple().exponent)}f")


def exact_money() -> AbstractContextManager[Context]:
    """A Decimal context that adds and subtracts Amounts without rounding. The
    40-character Amount permits both large integers and tiny fractions in one
    receipt, so keep all places plus a carry until ``to_cents`` rounds."""

    context = getcontext().copy()
    context.prec = max(context.prec, 82)
    return localcontext(context)


#: How far a Total may sit from the sum of its parts and still add up: a
#: receipt prints each amount rounded to the cent.
CENT = Decimal("0.01")


def adds_up(total: Decimal, parts: Decimal) -> bool:
    """Whether ``parts`` add up to ``total`` within a cent: the one owner of
    that rule. The dossier's Montos check and the 606 both read it."""

    with exact_money():
        return abs(total - parts) <= CENT


AMOUNT_PARTS = ("itbis", "legal_tip", "selective_tax", "other_taxes")


def stated_tip(facts: BusinessFacts) -> str | None:
    """The legal tip Montos states: its amount, or zero once a read or a
    person left it unknown. None on a record saved before Montos carried the
    tip, whose declaration alone holds it."""

    if isinstance(facts.legal_tip, Known):
        return facts.legal_tip.value
    return "0" if facts.legal_tip.origin is not None else None


def discount(facts: BusinessFacts | None) -> Decimal:
    """The discount Montos states: the amount read or typed, or zero."""

    if facts is not None and isinstance(facts.discount, Known):
        return Decimal(facts.discount.value)
    return Decimal(0)


def amount_parts(
    facts: BusinessFacts | None = None,
    declaration: DgiiDeclaration | None = None,
    *,
    itbis: str | None = None,
    legal_tip: str | None = None,
) -> tuple[Decimal, ...]:
    if facts is not None:
        _, known_itbis = total_and_itbis(facts)
        itbis = known_itbis if known_itbis is not None else itbis
        stated = stated_tip(facts)
        legal_tip = stated if stated is not None else legal_tip
    values = {
        "itbis": itbis,
        "legal_tip": legal_tip if legal_tip is not None else getattr(declaration, "legal_tip", None),
        "selective_tax": getattr(declaration, "selective_tax", None),
        "other_taxes": getattr(declaration, "other_taxes", None),
    }
    return tuple(amount_or_zero(values[name]) for name in AMOUNT_PARTS)


def net_amount(
    facts: BusinessFacts | None = None,
    declaration: DgiiDeclaration | None = None,
    *,
    total: str | None = None,
    itbis: str | None = None,
    legal_tip: str | None = None,
) -> NetAmount:
    """The document's Subtotal, beside the one the server calculates from the
    total and its parts. A calculated Subtotal adds the discount back, so it
    is the amount printed before it. Raw components support legacy
    minor-unit callers."""
    stated = None
    if facts is not None:
        stated = facts.net_amount
        known_total, known_itbis = total_and_itbis(facts)
        total = known_total if known_total is not None else total
        itbis = known_itbis if known_itbis is not None else itbis
    calculated = None
    if total is not None:
        parts = amount_parts(facts, declaration, itbis=itbis, legal_tip=legal_tip)
        with exact_money():
            calculated = exact_amount_text(Decimal(total) - sum(parts) + discount(facts))
    if isinstance(stated, Known):
        return NetAmount(
            amount=stated.value,
            source="read" if stated.origin in {"extracted", "qr_decoded"} else "edited",
            calculated=calculated,
        )
    return NetAmount(
        amount=calculated,
        source="calculated" if calculated is not None else None,
        calculated=calculated,
    )


def net_after_discount(
    facts: BusinessFacts | None = None,
    declaration: DgiiDeclaration | None = None,
    *,
    total: str | None = None,
) -> str | None:
    """The amount the record billed before its taxes and tip: the Subtotal
    less the discount. Monto facturado, the month's net and Registros take it."""

    subtotal = net_amount(facts, declaration, total=total).amount
    taken = discount(facts)
    if subtotal is None or not taken:
        return subtotal
    with exact_money():
        return exact_amount_text(Decimal(subtotal) - taken)


#: What a line printed with its ITBIS included divides by to state its amount
#: before ITBIS.
_WITH_ITBIS = {"18": Decimal("1.18"), "16": Decimal("1.16"), "exento": Decimal(1)}


def mixed_lines(
    read: Iterable[tuple[str | None, str | None, str | None]],
) -> tuple[ReceiptLine, ...] | None:
    """The lines of a read that can split a purchase, from each printed line's
    kind, amount and ITBIS rate. None unless every line has a kind and an
    amount and the receipt has both goods and services."""

    lines = []
    for kind, amount, rate in read:
        if kind is None or amount is None:
            return None
        lines.append(ReceiptLine(kind=kind, amount=amount, itbis_rate=rate))
    return tuple(lines) if {line.kind for line in lines} == {"good", "service"} else None


def line_split(facts: BusinessFacts, net: str | None) -> tuple[str, str] | None:
    """Servicios and Bienes of a mixed receipt, from its lines: the one owner
    of that split. The lines count only when their amounts before ITBIS add up
    to ``net``, the net after discount, to the cent. They are read as printed
    first; if that does not add up and every line states its rate, as printed
    with ITBIS included. None when they do not add up."""

    lines = facts.lines.value if isinstance(facts.lines, Known) else ()
    if net is None or not lines:
        return None
    with exact_money():
        target = to_cents(Decimal(net))
        rated = all(line.itbis_rate is not None for line in lines)
        for included in (False, True) if rated else (False,):
            sums = {"service": Decimal(0), "good": Decimal(0)}
            for line in lines:
                divisor = _WITH_ITBIS[line.itbis_rate] if included else Decimal(1)
                sums[line.kind] += Decimal(line.amount) / divisor
            if to_cents(sum(sums.values())) != target:
                continue
            services = to_cents(sums["service"])
            goods = target - services
            if 0 < services < MONEY_LIMIT and 0 < goods < MONEY_LIMIT:
                return money_text(services), money_text(goods)
    return None


def remaining_amount(net: str | None, typed: str | None) -> str | None:
    """Return the linked side's exact remainder, including zero.

    Return None if either amount is missing or the typed amount exceeds the net.
    """

    if net is None or typed is None:
        return None
    with exact_money():
        left = Decimal(net) - Decimal(typed)
        return exact_amount_text(left) if left >= 0 else None


def read_side(kind: object) -> AmountSide | None:
    """The side the reader's kind of a receipt names, or None: an unknown
    kind, or a read saved before the reader gave one."""

    return kind if kind in get_args(AmountSide) else None


def saved_side(declaration: PurchaseDeclaration) -> AmountSide | None:
    """The side a saved declaration states by the amounts it holds."""

    services, goods = (amount_or_zero(getattr(declaration, side)) > 0 for side in AMOUNT_SIDES)
    if services and goods:
        return "mixed"
    return "services" if services else "goods" if goods else None


def share_split(facts: BusinessFacts, net: str | None) -> tuple[str, str] | None:
    """Servicios and Bienes of a mixed receipt whose lines include their ITBIS
    and state no rate: each kind's share of ``net``. The lines count only when
    they add up to the receipt's total, so lines a photo cut never split it.
    Servicios rounds to the cent and Bienes is the rest."""

    lines = facts.lines.value if isinstance(facts.lines, Known) else ()
    total = facts.amount.value if isinstance(facts.amount, Known) else None
    if net is None or total is None or not lines:
        return None
    with exact_money():
        printed = sum(Decimal(line.amount) for line in lines)
        if printed <= 0 or to_cents(printed) != to_cents(Decimal(total)):
            return None
        service = sum(Decimal(line.amount) for line in lines if line.kind == "service")
        target = to_cents(Decimal(net))
        services = to_cents(target * service / printed)
        goods = target - services
        if 0 < services < MONEY_LIMIT and 0 < goods < MONEY_LIMIT:
            return money_text(services), money_text(goods)
    return None


def side_amounts(
    side: AmountSide | None, facts: BusinessFacts, net: str | None
) -> tuple[str | None, str | None]:
    """Servicios and Bienes of a purchase whose net goes to ``side``: the one
    owner of both amounts. One side takes the whole ``net``, the net after
    discount. A mixed receipt splits by its lines, exactly when they add up to
    the net and else by share. With no side, or a mixed receipt whose lines
    cannot split it, both are blank for a person to give."""

    if side == "mixed":
        return line_split(facts, net) or share_split(facts, net) or (None, None)
    base = Decimal(net) if side is not None and net is not None else None
    whole = money_text(base) if base is not None and 0 <= base < MONEY_LIMIT else None
    if whole is not None and Decimal(whole) >= MONEY_LIMIT:
        whole = None
    return (whole, None) if side == "services" else (None, whole)


def total_and_itbis(facts: BusinessFacts) -> tuple[str | None, str | None]:
    fiscal = facts.fiscal
    return (
        facts.amount.value if isinstance(facts.amount, Known) else None,
        fiscal.itbis.value
        if fiscal is not None and isinstance(fiscal.itbis, Known)
        else None,
    )


def _confirmed_type(declaration: PurchaseDeclaration) -> str | None:
    return None if declaration.category_suggested else declaration.category


def _amounts(declaration: PurchaseDeclaration) -> tuple[Decimal | None, ...]:
    return tuple(
        None if value is None else Decimal(value)
        for value in (getattr(declaration, side) for side in AMOUNT_SIDES)
    )


def changes_recorded_refund(
    current: PurchaseDeclaration | None, declared: PurchaseDeclaration
) -> bool:
    """Whether a 606 write moves what an approval recorded in the money: the
    actual refund and the purchase it is linked to. Neither is a 606 column."""

    before = current or PurchaseReview()
    return (before.actual_refund, before.purchase_activity_id) != (
        declared.actual_refund,
        declared.purchase_activity_id,
    )


def states_declaration(document_type: DocumentType, facts: BusinessFacts) -> bool:
    """Whether the facts of a record with no saved declaration state its own:
    an expense the 606 takes. The review of an open one builds it, and an
    approved one saved with none reports it."""

    return (
        isinstance(facts.kind, Known)
        and facts.kind.value == "expense"
        and takes_purchase_declaration(document_type, facts)
    )


def paying_account_type(facts: BusinessFacts, types: Mapping[str, str]) -> str | None:
    """The type of the Business account a person stated paid the record, from
    the Business's listed accounts by id."""

    funding = facts.funding.value if isinstance(facts.funding, Known) else None
    if not isinstance(funding, BusinessAccountFunding):
        return None
    return types.get(str(funding.account_id))


def declaration_from_facts(
    facts: BusinessFacts, account_type: str | None
) -> PurchaseDeclaration | None:
    """The 606 declaration of a local expense receipt, from its stored facts.

    None when the 606 does not report it: no RNC, no fiscal number, or a
    consumer one (B02, E32). The expense type stays unknown for a person, so
    neither amount side is filled. ``account_type`` is the account a person
    stated paid it; with none, Forma de Pago stays blank for a person to set.
    """

    rnc = _fiscal(facts, "rnc")
    number = normalized_ncf(_fiscal(facts, "ecf") or _fiscal(facts, "ncf"))
    if rnc is None or number is None or kept_off_606(number):
        return None
    review = PurchaseReview(payment_method=PAYMENT_FORM_BY_ACCOUNT_TYPE.get(account_type))
    return apply_purchase(None, review).model_copy(update={"id_type": id_type_of(facts)})


def id_type_of(facts: BusinessFacts) -> str | None:
    """The Tipo Id the supplier's RNC states: 1 for an RNC, 2 for a cédula."""

    return counterparty_id_type(_fiscal(facts, "rnc"))


def sale_id_type_options(facts: BusinessFacts) -> tuple[str, ...]:
    kind = id_type_of(facts)
    return (kind, "3") if kind is not None else ("3",)


def stated_id_type(
    facts: BusinessFacts, declaration: DgiiDeclaration | None
) -> DgiiDeclaration | None:
    """The current counterparty states the Tipo Id, except a chosen passport."""

    if declaration is None or (
        isinstance(declaration, SalesDeclaration) and declaration.id_type == "3"
    ):
        return declaration
    kind = id_type_of(facts)
    return (
        declaration
        if declaration.id_type == kind
        else declaration.model_copy(update={"id_type": kind})
    )


def _fiscal(facts: BusinessFacts, name: str) -> str | None:
    fact = getattr(facts.fiscal, name, None)
    return fact.value if isinstance(fact, Known) and fact.value else None
