"""What a person should look at again before approving a receipt.

A flag never changes a stored value: the RNC and NCF stay exactly as read.
Normalizing happens here, for the comparison only. Every flag is a Listos gap
(``bandeja_group.RULE``), which an accept names to go over it. The 606 export
still refuses the ``confirm`` ones.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any, Literal, NamedTuple

from argus.domain.business import fiscal_identity
from argus.domain.business.contracts.checks import DgiiQr
from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
)
from argus.domain.business.contracts.dossier import AmountsCheck, ReviewFlag
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.dgii_606_rules import itbis_limit
from argus.domain.business.fiscal_identity import (
    identity_digits,
    ncf_code,
    normalized_ncf,
)
from argus.domain.business.purchase_review import (
    AMOUNT_PARTS,
    adds_up,
    amount_parts,
    discount,
    exact_amount_text,
    exact_money,
    net_amount,
)
from argus.domain.business.rnc_registry import RncRegistry, UnknownRncRegistry


def _known(fact: object) -> str | date | None:
    return fact.value if isinstance(fact, Known) else None


def itbis_too_high(total: Decimal, itbis: Decimal, on: date | None = None) -> bool:
    """ITBIS above the ceiling the 606 holds a row for, read on the pre-tax
    amount. A lower ITBIS (16%, exempt items) is never flagged."""

    base = net_amount(total=str(total), itbis=str(itbis))
    return itbis > itbis_limit(Decimal(base.amount), on)


class NumberWitness(NamedTuple):
    """What the record's document says its number is: the e-NCF of the
    receipt's DGII QR, and the reader's original value (``read_number``). A
    record typed by hand has neither."""

    qr: DgiiQr | None = None
    read: str | None = None


def ncf_type_flag(number: str | None, witness: NumberWitness) -> ReviewFlag | None:
    """The one owner of "the number agrees with its document", judged on every
    read and never stored. The document's number is the QR's e-NCF, or with no
    QR the reader's original value. Only another comprobante type is a flag:
    other digits of the same type are a fix. Against the QR, DGII's own data,
    the flag is ``confirm`` and the 606 holds the record (``dgii_line``);
    against the read, an accept over it clears it."""

    said, confirm = (witness.qr.encf, True) if witness.qr else (witness.read, False)
    shown, documented = ncf_code(number), ncf_code(said)
    if shown is None or documented is None or shown == documented:
        return None
    return ReviewFlag(code="ncf_type_differs", field="ncf", confirm=confirm)


def read_number(revisions: Iterable[tuple[str, Mapping[str, Any] | None]]) -> str | None:
    """The reader's original value for the number, from the draft's history
    as ``(actor_kind, after_facts.fiscal)`` in version order: the number of the
    last reader revision that the reader wrote itself. A person's value a
    later read kept is not a read."""

    found = None
    for actor_kind, fiscal in revisions:
        if actor_kind != "extractor" or not fiscal:
            continue
        fact = next(
            (
                fiscal[name]
                for name in ("ecf", "ncf")
                if (fiscal.get(name) or {}).get("state") == "known"
            ),
            None,
        )
        if fact is not None and fact.get("origin") == "extracted":
            found = fact.get("value")
    return found


def review_flags(
    facts: BusinessFacts, registry: RncRegistry | None = None,
    *, declaration: DgiiDeclaration | None = None,
    witness: NumberWitness | None = None,
) -> tuple[ReviewFlag, ...]:
    """A number the DGII register lists is never a check-digit flag, the same
    rule the 606 export applies. ``witness`` is what the record's document
    says its number is; with none the number is not compared."""

    fiscal = facts.fiscal
    if fiscal is None:
        return ()
    flags = []
    digits = identity_digits(_known(fiscal.rnc))
    verdict = fiscal_identity.taxpayer_id_validity(digits, registry or UnknownRncRegistry())
    if verdict == "check_digit":
        flags.append(ReviewFlag(code="rnc_check_digit", field="rnc", confirm=True))
    number = _known(fiscal.ecf) or _known(fiscal.ncf)
    if number and normalized_ncf(number) is None:
        flags.append(ReviewFlag(code="ncf_malformed", field="ncf", confirm=True))
    contradicted = ncf_type_flag(number, witness or NumberWitness())
    if contradicted is not None:
        flags.append(contradicted)
    total, itbis = _known(facts.amount), _known(fiscal.itbis)
    if (
        total is not None
        and itbis is not None
        and itbis_too_high(Decimal(total), Decimal(itbis), _known(facts.occurred_on))
    ):
        flags.append(ReviewFlag(code="itbis_high", field="itbis", confirm=False))
    amounts = _amounts_result(facts, declaration)
    if isinstance(amounts, ReviewFlag):
        flags.append(amounts)
    return tuple(flags)


def amounts_check(
    facts: BusinessFacts, declaration: DgiiDeclaration | None = None
) -> AmountsCheck:
    result = _amounts_result(facts, declaration)
    if isinstance(result, ReviewFlag):
        return AmountsCheck(state="difference", difference=result.difference)
    return AmountsCheck(state=result)


def _amounts_result(
    facts: BusinessFacts, declaration: DgiiDeclaration | None
) -> Literal["unchecked", "adds_up"] | ReviewFlag:
    """Whether the Total is the Subtotal less its discount plus its taxes and
    tip: the one owner of the ``amounts_mismatch`` flag and of the dossier's
    Montos check. It
    answers ``unchecked`` for a record with no fiscal facts, without a Total
    or a Subtotal, and while an unknown ITBIS leaves a gap it could close."""

    total = _known(facts.amount)
    if facts.fiscal is None or total is None:
        return "unchecked"
    itbis = _known(facts.fiscal.itbis)
    with exact_money():
        net = net_amount(facts, declaration)
        if net.amount is None:
            return "unchecked"
        parts = amount_parts(facts, declaration)
        taken = discount(facts)
        computed = Decimal(net.amount) - taken + sum(parts)
        difference = Decimal(total) - computed
    # An unknown ITBIS counts as zero and can only close a gap the Total leaves.
    if not adds_up(Decimal(total), computed) and (itbis is not None or difference < 0):
        return ReviewFlag(
            code="amounts_mismatch", field="amount", confirm=False,
            computed_sum=exact_amount_text(computed), difference=exact_amount_text(difference),
            includes_extra_charges=bool(taken) or any(value for name, value in zip(AMOUNT_PARTS, parts, strict=True) if name != "itbis"),
        )
    return "adds_up" if itbis is not None else "unchecked"
