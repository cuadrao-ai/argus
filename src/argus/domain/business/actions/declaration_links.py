"""How a write turns into the declaration a draft saves and the fields it
holds apart from their source. A save and the amounts preview both run it."""

from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from argus.domain.business.actions.fiscal import validate_changed_dates
from argus.domain.business.amount_inheritance import (
    LinkedSources,
    held_apart,
    inherit_amounts,
    inheritance_overrides,
    inheritance_state,
    split_over_net,
    written_from,
)
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
    PurchaseDeclaration,
    SalePaymentSplit,
)
from argus.domain.business.contracts.facts import BusinessFacts
from argus.domain.business.purchase_review import (
    apply_payment_split,
    kept_sources,
    net_after_discount,
    payment_following_total,
    stated_id_type,
)


class Written(NamedTuple):
    stored: DgiiDeclaration | None
    declared: DgiiDeclaration | None
    overrides: tuple[str, ...]


def written_declaration(
    facts: BusinessFacts,
    stored: DgiiDeclaration | None,
    declare: Callable[[DgiiDeclaration | None], DgiiDeclaration | None],
    previous: tuple[str, ...] | None,
    bill_mark: str | None,
    linked: LinkedSources,
    *,
    retyped: bool = False,
    written: tuple[str, ...] = (),
    restore: tuple[str, ...] = (),
    amount_derived: bool,
    unsaved: bool,
) -> Written:
    """A person's write over ``stored``: the declaration it starts from,
    ``declare``'s answer to it and the fields it holds apart."""

    stored = written_from(facts, stored, previous, bill_mark, linked)
    declared = declare(stored)
    validate_changed_dates(stored, declared)
    declared = kept_sources(stored, declared)
    return Written(stored, declared, inheritance_overrides(
        facts, stored, declared,
        None if retyped else previous,
        written=written,
        restore=restore,
        amount_derived=amount_derived,
        linked=linked,
        unsaved=unsaved,
    ))


def saved_declaration_links(
    before: BusinessFacts,
    after: BusinessFacts,
    declaration: DgiiDeclaration | None,
    previous: tuple[str, ...] | None,
    bill_mark: str | None,
    overrides: tuple[str, ...] | None,
    sources: Callable[[BusinessFacts, DgiiDeclaration | None], LinkedSources],
    *,
    written: bool,
    venta: bool,
    amount_derived: bool,
    side_edited: bool = False,
) -> tuple[DgiiDeclaration | None, tuple[str, ...]]:
    """The declaration a revision saves and its overrides. One a person did
    not just write (``written``) is the draft's own, as the draft showed it."""

    if declaration is None and venta:
        declaration = apply_payment_split(None, SalePaymentSplit())
    if not written:
        declaration = payment_following_total(declaration, before, after)
    linked = sources(after, declaration)
    if not written:
        declaration = written_from(before, declaration, previous, bill_mark, linked)
    if overrides is None:
        overrides = inheritance_overrides(
            before, declaration, None, previous,
            amount_derived=amount_derived, linked=linked,
        )
    if linked.amounts_only and before != after:
        changed = set()
        if before.occurred_on.value != after.occurred_on.value:
            changed.add("occurred_on")
        linked = replace(linked, corrected_sources=frozenset(changed))
        if previous is None and changed:
            # Older declarations tracked a manual value by its difference from
            # the old source. Preserve it before applying the corrected source.
            manual = {
                target for target, state in inheritance_state(before, declaration, None, linked).items()
                if state.field in changed and not state.inherited
            }
            overrides = tuple(sorted(set(overrides) | manual))
    overrides = held_apart(after, getattr(declaration, "form", None), overrides)
    if side_edited and isinstance(declaration, PurchaseDeclaration):
        if split_over_net(declaration, overrides, net_after_discount(after, declaration)):
            raise ActionError("invalid_input", "fiscal_split_over_net")
    return stated_id_type(after, inherit_amounts(after, declaration, overrides, linked)), overrides
