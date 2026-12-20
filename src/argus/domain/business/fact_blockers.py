"""Fact-level draft blockers without the Business actions or ingestion graph."""

from __future__ import annotations

from decimal import Decimal

from argus.domain.business.accepted_dates import reader_date_reason
from argus.domain.business.contracts.dgii import DgiiDeclaration
from argus.domain.business.contracts.dossier import AccountChoice, Blocker
from argus.domain.business.contracts.facts import (
    BusinessAccountFunding,
    BusinessFacts,
    Known,
)
from argus.domain.business.dgii_validation import credit_note
from argus.domain.business.fiscal_identity import NoteKind, ncf_code, ncf_kind, note_kind
from argus.domain.recording.money_schemas import ELIGIBILITY


def fiscal_number(facts: BusinessFacts) -> str | None:
    if facts.fiscal is None:
        return None
    for fact in (facts.fiscal.ecf, facts.fiscal.ncf):
        if isinstance(fact, Known):
            return fact.value
    return None


def refund_shaped(facts: BusinessFacts) -> bool:
    """A refund, or a document whose fiscal number is a credit note."""

    kind = facts.kind.value if isinstance(facts.kind, Known) else None
    return kind == "refund" or credit_note(fiscal_number(facts))


def comprobante_type(facts: BusinessFacts) -> str | None:
    """The type a record shows, B02 or E31: the code of its own number, the
    e-CF, else the NCF, when DGII defines it. None with no number, a malformed
    one or a code the type table does not list. The one owner of the
    dossier's ``comprobante_type``; nothing stores it."""

    number = fiscal_number(facts)
    return ncf_code(number) if ncf_kind(number) else None


def record_note(facts: BusinessFacts, declaration: DgiiDeclaration | None) -> NoteKind | None:
    """The note a record is, or None for a regular one: the one owner of the
    dossier's ``note_kind``. Its comprobante number says so first, the e-CF,
    else the NCF. A record with no note number is a credit note when it is a
    refund, or when its declaration holds a refund or a comprobante it modifies."""

    named = note_kind(fiscal_number(facts))
    if named is not None:
        return named
    held = declaration is not None and (
        getattr(declaration, "actual_refund", False) or declaration.modified_ncf is not None
    )
    return "credit" if held or refund_shaped(facts) else None


def account_blocker(
    facts: BusinessFacts, accounts: tuple[AccountChoice, ...]
) -> Blocker | None:
    """What holds a record on the Business account it names, as approval reads
    ``accounts`` (``validate_facts``): one missing or archived, or in another
    currency, and for income or a refund one of a type it cannot use."""

    if not isinstance(facts.funding, Known) or not isinstance(
        facts.funding.value, BusinessAccountFunding
    ):
        return None
    account = next(
        (item for item in accounts if item.id == facts.funding.value.account_id),
        None,
    )
    if account is None:
        return Blocker(code="business_record_not_found", field="funding")
    if isinstance(facts.currency, Known) and account.currency != facts.currency.value:
        return Blocker(code="import_currency_mismatch", field="funding")
    kind = facts.kind.value if isinstance(facts.kind, Known) else None
    if kind in ("income", "refund") and account.type not in ELIGIBILITY[kind]:
        return Blocker(code="account_ineligible", field="funding")
    return None


def blockers(facts: BusinessFacts, accounts: tuple[AccountChoice, ...]) -> list[Blocker]:
    result = [
        Blocker(code="fact_required", field=name)
        for name in ("kind", "amount", "currency", "occurred_on")
        if not isinstance(getattr(facts, name), Known)
    ]
    reason = reader_date_reason(facts.occurred_on.value)
    if reason is not None:
        result.append(Blocker(code=reason.code, field="occurred_on", min_date=reason.min_date, today=reason.today))
    if refund_shaped(facts) and not isinstance(facts.funding, Known):
        # A purchase or a sale records with no payment answer. A credit note
        # stays with the account it returns money to.
        result.append(Blocker(code="fact_required", field="funding"))
    if isinstance(facts.kind, Known) and facts.kind.value not in {
        "expense",
        "income",
        "refund",
    }:
        result.append(Blocker(code="activity_kind_unsupported", field="kind"))
    if (
        isinstance(facts.kind, Known)
        and facts.kind.value in {"income", "refund"}
        and isinstance(facts.funding, Known)
        and not isinstance(facts.funding.value, BusinessAccountFunding)
    ):
        result.append(Blocker(code="business_funding_unsupported", field="funding"))
    if isinstance(facts.kind, Known) and facts.kind.value in {"income", "refund"}:
        held = account_blocker(facts, accounts)
        if held is not None:
            result.append(held)
    if (
        isinstance(facts.kind, Known)
        and facts.kind.value == "income"
        and isinstance(facts.category_id, Known)
        and facts.category_id.value is not None
    ):
        result.append(Blocker(code="business_category_unsupported", field="category_id"))
    if isinstance(facts.amount, Known) and Decimal(facts.amount.value) <= 0:
        result.append(Blocker(code="amount_positive_required", field="amount"))
    if (
        isinstance(facts.business_share, Known)
        and facts.business_share.value.kind == "partial"
    ):
        # A personal receipt (none) is approved and left out of the totals;
        # a partial share has no recording rule yet.
        result.append(
            Blocker(code="business_allocation_unsupported", field="business_share")
        )
    return result
