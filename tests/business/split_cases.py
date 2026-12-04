"""Receipts and reads the Servicios and Bienes tests share, as plain values."""

from datetime import date
from uuid import UUID

from argus.domain.business.amount_inheritance import (
    NO_SOURCES,
    LinkedSources,
    inherit_amounts,
    inheritance_state,
)
from argus.domain.business.contracts.dgii import (
    DeclarationSuggestions,
    PurchaseDeclaration,
    PurchaseReview,
)
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts, Known
from argus.domain.business.dgii_validation import purchase_calculated
from argus.domain.business.purchase_review import (
    AMOUNT_SIDES,
    apply_purchase,
    declaration_from_facts,
)

DAY = date(2026, 9, 5)
RNC = "101234567"
NCF = "B0100000042"


def known(value: object) -> Known:
    return Known(value=value, origin="extracted", source_ids=(UUID(int=1),))


def receipt(
    total: str = "1180.00",
    itbis: str = "180.00",
    *,
    subtotal: str | None = None,
    discount: str | None = None,
    **facts: object,
) -> BusinessFacts:
    """A purchase as the reader leaves it: 1,000 before ITBIS unless told otherwise."""

    values = {
        "kind": known("expense"),
        "amount": known(total),
        "currency": known("DOP"),
        "occurred_on": known(DAY),
        "fiscal": FiscalFacts(rnc=known(RNC), ncf=known(NCF), itbis=known(itbis)),
        **facts,
    }
    if subtotal is not None:
        values["net_amount"] = known(subtotal)
    if discount is not None:
        values["discount"] = known(discount)
    return BusinessFacts(**values)


def following(side: str, source: str = "reading", **more: object) -> LinkedSources:
    """An open review whose Servicios and Bienes follow the suggested ``side``."""

    return LinkedSources(
        DeclarationSuggestions.model_validate({"amount_side": {"value": side, "source": source}}),
        **more,
    )


def suggested(category: str) -> LinkedSources:
    return LinkedSources(
        DeclarationSuggestions.model_validate(
            {"category": {"value": category, "source": "last_choice"}}
        )
    )


def declared(facts: BusinessFacts, **answers: object) -> PurchaseDeclaration:
    return apply_purchase(declaration_from_facts(facts, None), PurchaseReview(**answers))


def sides(
    facts: BusinessFacts,
    declaration: PurchaseDeclaration,
    overrides: tuple[str, ...] | None,
    linked: LinkedSources = NO_SOURCES,
) -> dict:
    """What Datos fiscales shows for Servicios and Bienes, and the total the 606 writes."""

    shown = inherit_amounts(facts, declaration, overrides, linked)
    state = inheritance_state(facts, shown, overrides, linked)
    return {
        **{side: getattr(shown, side) for side in AMOUNT_SIDES},
        "links": {
            side: [state[side].field, state[side].value, state[side].inherited, list(state[side].paired_with)]
            for side in AMOUNT_SIDES
        },
        "billed": purchase_calculated(facts, shown, overrides).billed_amount,
    }
