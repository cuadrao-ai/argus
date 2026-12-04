"""What a person should look at again before approving a receipt.

A flag never changes a stored value: the RNC and NCF stay exactly as read.
Normalizing happens here, for the comparison only. Every flag is a Listos gap
(``bandeja_group.RULE``), which an accept names to go over it. The 606 export
still refuses the ``confirm`` ones.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
)
from argus.domain.business.contracts.dossier import AmountsCheck, ReviewFlag
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.dgii_606_rules import itbis_limit
from argus.domain.business.fiscal_identity import (
    cedula_check_digit_ok,
    identity_digits,
    normalized_ncf,
    rnc_check_digit_ok,
)
from argus.domain.business.purchase_review import (
    AMOUNT_PARTS,
    amount_parts,
    discount,
    exact_amount_text,
    net_amount,
)
from argus.domain.business.rnc_registry import RncRegistry, UnknownRncRegistry

CHECK_DIGIT = {9: rnc_check_digit_ok, 11: cedula_check_digit_ok}


def _known(fact: object) -> str | date | None:
    return fact.value if isinstance(fact, Known) else None


def itbis_too_high(total: Decimal, itbis: Decimal, on: date | None = None) -> bool:
    """ITBIS above the ceiling the 606 holds a row for, read on the pre-tax
    amount. A lower ITBIS (16%, exempt items) is never flagged."""

    base = net_amount(total=str(total), itbis=str(itbis))
    return itbis > itbis_limit(Decimal(base.amount), on)


def review_flags(
    facts: BusinessFacts, registry: RncRegistry | None = None,
    *, declaration: DgiiDeclaration | None = None,
) -> tuple[ReviewFlag, ...]:
    """A number the DGII register lists is never a check-digit flag, the same
    rule the 606 export applies."""

    fiscal = facts.fiscal
    if fiscal is None:
        return ()
    flags = []
    digits = identity_digits(_known(fiscal.rnc))
    check = CHECK_DIGIT.get(len(digits or ""))
    if (
        check is not None
        and not check(digits)
        and (registry or UnknownRncRegistry()).lookup(digits) is None
    ):
        flags.append(ReviewFlag(code="rnc_check_digit", field="rnc", confirm=True))
    number = _known(fiscal.ecf) or _known(fiscal.ncf)
    if number and normalized_ncf(number) is None:
        flags.append(ReviewFlag(code="ncf_malformed", field="ncf", confirm=True))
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
    tip: the one owner
    of the ``amounts_mismatch`` flag and of the dossier's Montos check. It
    answers ``unchecked`` for a record with no fiscal facts, without a Total
    or a Subtotal, and while an unknown ITBIS leaves a gap it could close."""

    total = _known(facts.amount)
    if facts.fiscal is None or total is None:
        return "unchecked"
    itbis = _known(facts.fiscal.itbis)
    with localcontext() as context:
        # The 40-character Amount permits both large integers and tiny fractions
        # in one receipt. Keep all places plus a carry when combining them.
        context.prec = max(context.prec, 82)
        net = net_amount(facts, declaration)
        if net.amount is None:
            return "unchecked"
        parts = amount_parts(facts, declaration)
        taken = discount(facts)
        computed = Decimal(net.amount) - taken + sum(parts)
        difference = Decimal(total) - computed
    # An unknown ITBIS counts as zero and can only close a gap the Total leaves.
    if difference < Decimal("-0.01") or (itbis is not None and difference > Decimal("0.01")):
        return ReviewFlag(
            code="amounts_mismatch", field="amount", confirm=False,
            computed_sum=exact_amount_text(computed), difference=exact_amount_text(difference),
            includes_extra_charges=bool(taken) or any(value for name, value in zip(AMOUNT_PARTS, parts, strict=True) if name != "itbis"),
        )
    return "adds_up" if itbis is not None else "unchecked"
