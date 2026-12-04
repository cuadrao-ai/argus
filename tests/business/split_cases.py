"""Receipts and reads the Servicios and Bienes tests share, as plain values."""

from datetime import date
from uuid import UUID

from argus.domain.business.amount_inheritance import (
    APPROVED,
    NO_SOURCES,
    LinkedSources,
    inherit_amounts,
    inheritance_overrides,
    inheritance_state,
    written_from,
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


def single_kind() -> dict[str, dict]:
    """Every #2307 case of a receipt with one kind of line, by name."""

    plain = receipt()
    discounted = receipt("1062.00", "162.00", subtotal="1000.00", discount="100.00")
    calculated = receipt("1062.00", "162.00", discount="100.00")
    swallowed = receipt("180.00", "180.00", subtotal="100.00", discount="250.00")
    goods = declared(plain, category="09")
    both = goods.model_copy(update={"services_amount": "300.00", "goods_amount": "700.00"})
    held = inheritance_overrides(plain, inherit_amounts(plain, goods, ()), both, ())
    restored = inheritance_overrides(plain, both, None, held, restore=("services_amount",))
    built = declaration_from_facts(plain, None)
    review = LinkedSources(suggested("09").suggestions, built=built)
    return {
        "suggested goods": sides(plain, built, None, suggested("09")),
        "suggested services": sides(plain, built, None, suggested("02")),
        "no tipo de gasto": sides(plain, built, None),
        "confirmed goods": sides(plain, goods, ()),
        "confirmed services": sides(plain, declared(plain, category="02"), ()),
        "every service type": {
            code: sides(plain, declared(plain, category=code), ())["services_amount"]
            for code in ("01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11")
        },
        "both sides typed": {"overrides": list(held), **sides(plain, both, held)},
        "both sides restored": {"overrides": list(restored), **sides(plain, both, restored)},
        "tipo de gasto changed": sides(
            plain, inherit_amounts(plain, goods, ()).model_copy(update={"category": "02"}), ()
        ),
        "saved before overrides, equal": sides(
            plain, goods.model_copy(update={"goods_amount": "1000.00"}), None
        ),
        "saved before overrides, different": sides(
            plain, goods.model_copy(update={"goods_amount": "950.00"}), None
        ),
        "approved": sides(plain, goods.model_copy(update={"goods_amount": "950.00"}), None, APPROVED),
        "unchanged review": list(
            inheritance_overrides(
                plain, written_from(plain, None, None, None, review),
                written_from(plain, None, None, None, review), None,
                amount_derived=True, linked=review,
            )
        ),
        "discount, services": sides(discounted, declared(discounted, category="02"), ()),
        "discount, goods": sides(discounted, declared(discounted, category="09"), ()),
        "discount, calculated subtotal": sides(calculated, declared(calculated, category="09"), ()),
        "discount above the subtotal": sides(swallowed, declared(swallowed, category="09"), ()),
        "subtotal typed": sides(
            receipt(subtotal="900.00"), declared(plain, category="09"), ()
        ),
    }
