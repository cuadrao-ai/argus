from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from argus.domain.business.amount_inheritance import inherits, split_over_net
from argus.domain.business.contracts.checks import DgiiQr
from argus.domain.business.contracts.dgii import (
    MONEY_LIMIT,
    MONEY_PATTERN,
    DgiiDeclaration,
    PurchaseCalculated,
    PurchaseDeclaration,
    SalesDeclaration,
    amount_or_zero,
    money_text,
)
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.dgii_columns import OPTIONAL_AMOUNTS, PAYMENT_BUCKETS
from argus.domain.business.document_type import (
    SALE,
    TYPE_KINDS,
    DocumentType,
    direction,
)
from argus.domain.business.fiscal_identity import (
    COUNTERPARTY_ID_LENGTH,
    client_required,
    credit_note,
    credit_original,
    debit_note,
    ncf_kind,
    normalized_ncf,
    normalized_taxpayer_id,
    sale_buyer_identity,
    valid_foreign_id,
)
from argus.domain.business.purchase_review import (
    AMOUNT_SIDES,
    adds_up,
    net_after_discount,
    sale_payment,
)


@dataclass(frozen=True)
class FiscalRecord:
    activity_id: str
    activity_revision: int
    draft_id: str
    approved_revision: int
    occurred_on: date
    amount: str
    currency: str
    kind: str
    #: The one owner of purchase or sale: the draft's type, or for money with
    #: no draft the type whose kinds include it. None is on neither form.
    document_type: DocumentType | None
    facts: BusinessFacts
    declaration: DgiiDeclaration | None
    source_ids: tuple[str, ...]
    # Paid from the owner's own money: the money write refuses to refund it.
    no_account: bool = False
    # The owner's Personal mark and the accountant's 606 answer as the draft
    # stands now, not at approval: both change afterwards, and month close,
    # Registros and the export handoff read them from the same place.
    personal: bool = False
    include_606: bool | None = None
    fiscal_overrides: tuple[str, ...] | None = None
    #: The DGII QR the receipt carried: its e-NCF witnesses the record's number
    #: (``review_flags.ncf_type_flag``).
    dgii_qr: DgiiQr | None = None
    #: The due date a person set in review, as the draft stands now.
    due_on: date | None = None


def reportable_607(value: str | None) -> bool:
    number = normalized_ncf(value)
    return number is not None and not number.startswith("E")


DECLARABLE_CURRENCY = "DOP"


def declarable(currency: str) -> bool:
    """A 606 or 607 line is stated in pesos. A document in any other currency
    needs a conversion the forms do not carry, so it is on neither form."""

    return currency == DECLARABLE_CURRENCY


def _fiscal_value(
    facts: BusinessFacts,
    declaration: DgiiDeclaration | None,
    overrides: tuple[str, ...] | None,
    name: str,
) -> str | None:
    fact = getattr(facts.fiscal, name, None)
    value = fact.value if isinstance(fact, Known) else None
    if name == "itbis" and declaration is not None:
        declared = declaration.itbis
        if declared is not None or not inherits(name, declared, value, overrides):
            return declared
    return value


def fact_value(record: FiscalRecord, name: str) -> str | None:
    return _fiscal_value(record.facts, record.declaration, record.fiscal_overrides, name)


def purchase_calculated(
    facts: BusinessFacts,
    declaration: DgiiDeclaration | None,
    overrides: tuple[str, ...] | None,
) -> PurchaseCalculated | None:
    """Total Monto Facturado and ITBIS por Adelantar of a purchase, the one
    owner of both: the 606 line writes them and the dossier shows them. A
    blank Servicios, Bienes or llevado al costo counts as zero."""

    if not isinstance(declaration, PurchaseDeclaration):
        return None
    itbis = _fiscal_value(facts, declaration, overrides, "itbis")
    return PurchaseCalculated(
        billed_amount=money_text(
            amount_or_zero(declaration.services_amount)
            + amount_or_zero(declaration.goods_amount)
        ),
        itbis_advance=None
        if itbis is None
        else money_text(
            Decimal(money_text(Decimal(itbis))) - amount_or_zero(declaration.itbis_cost)
        ),
    )


def billed_is_net(services: str | None, goods: str | None, net: str | None) -> bool:
    """Whether Servicios plus Bienes, a blank one as zero, is the purchase's
    net after discount, within the cent ``adds_up`` allows. The one owner of
    that check: the 606 refuses a line that fails it, and the Bienes and
    Servicios totals count a blank side as zero only where it holds."""

    return net is not None and adds_up(
        Decimal(net), amount_or_zero(services) + amount_or_zero(goods)
    )


def is_credit(record: FiscalRecord) -> bool:
    return credit_note(fact_value(record, "ecf") or fact_value(record, "ncf"))


def is_debit(record: FiscalRecord) -> bool:
    return debit_note(fact_value(record, "ecf") or fact_value(record, "ncf"))


def sale_credit_original(
    record: FiscalRecord, originals: dict[str, FiscalRecord]
) -> FiscalRecord | None:
    """The original sale the 607 validator uses for a credit note."""
    from argus.domain.business.dgii_line import confirmed_declaration

    declaration = confirmed_declaration(record)
    if not isinstance(declaration, SalesDeclaration) or not is_credit(record):
        return None
    modified = normalized_ncf(declaration.modified_ncf)
    return next(
        (
            item
            for item in originals.values()
            if direction(item.document_type) is SALE
            and not is_credit(item)
            and normalized_ncf(fact_value(item, "ncf")) == modified
        ),
        None,
    )


def sale_client_basis(
    original: FiscalRecord | None,
) -> tuple[str | None, str] | None:
    """The original sale's fiscal inputs for the common buyer rule."""
    return (fact_value(original, "ncf"), original.amount) if original else None


def sale_line_gross(values: Mapping[str, str | None]) -> Decimal:
    """The gross represented by a sale line's own complete amount columns."""
    return sum(
        (
            amount_or_zero(values[name] or None)
            for name in ("billed_amount", "itbis", "selective_tax", "other_taxes", "legal_tip")
        ),
        Decimal(0),
    )


def record_issues(
    record: FiscalRecord,
    originals: dict[str, FiscalRecord],
    *,
    filer_identity: str | None,
    period_end: date | None = None,
) -> list[dict]:
    issues = []

    def issue(code: str, field: str) -> None:
        issues.append({"code": code, "activity_id": record.activity_id, "field": field})

    from argus.domain.business.dgii_line import REQUIRED_ZERO_606, confirmed_declaration

    declaration = confirmed_declaration(record)
    printed = fact_value(record, "ecf") or fact_value(record, "ncf")
    ncf = normalized_ncf(printed)
    date_changed = (
        not isinstance(record.facts.occurred_on, Known)
        or record.facts.occurred_on.value != record.occurred_on
    )
    if declaration is None:
        issue("fiscal_declaration_missing", "declaration")
        if direction(record.document_type) is SALE:
            if date_changed:
                issue("fiscal_activity_revision_changed", "occurred_on")
            if printed and ncf is None:
                issue("fiscal_ncf_unsupported", "ncf")
            buyer = sale_buyer_identity(fact_value(record, "rnc"), filer_identity)
            if ncf and client_required(ncf, record.amount) and normalized_taxpayer_id(buyer) is None:
                issue("fiscal_sale_client_required", "rnc")
        return issues
    if record.kind not in TYPE_KINDS[record.document_type]:
        # Recorded before the type owned the kind: the money says one
        # direction, the document the other. Held until a person settles it.
        issue("fiscal_direction_conflict", "kind")
    if not declarable(record.currency):
        issue("fiscal_conversion_required", "currency")
    if record.approved_revision < 1 or not record.source_ids:
        issue("fiscal_approval_evidence_missing", "approved_revision")
    purchase = isinstance(declaration, PurchaseDeclaration)

    def supported(number: str | None) -> bool:
        allows = ncf_kind(number)
        return allows is not None and (
            allows.purchase_606 if purchase else allows.sale_607
        )

    if not supported(ncf):
        issue("fiscal_ncf_unsupported", "ncf")
    if declaration.modified_ncf is not None and not supported(declaration.modified_ncf):
        issue("fiscal_ncf_unsupported", "modified_ncf")
    if date_changed:
        issue("fiscal_activity_revision_changed", "occurred_on")
    if not isinstance(record.facts.amount, Known) or Decimal(
        record.facts.amount.value
    ) != Decimal(record.amount):
        issue("fiscal_activity_revision_changed", "amount")
    tax = fact_value(record, "itbis")
    if tax is None:
        issue("fiscal_fact_required", "itbis")
    elif re.fullmatch(MONEY_PATTERN, tax) is None:
        issue("fiscal_amount_precision_or_limit", "itbis")
    optional = {
        "itbis",
        "modified_ncf",
        "paid_on",
        "withheld_on",
        "income_withholding_type",
        "purchase_activity_id",
        "actual_refund",
        "itbis_perceived",
        "income_perceived",
        *OPTIONAL_AMOUNTS,
    }
    if isinstance(declaration, PurchaseDeclaration):
        optional.update(REQUIRED_ZERO_606)
    original_sale = sale_credit_original(record, originals)
    consumption = isinstance(declaration, SalesDeclaration) and not client_required(
        ncf, record.amount, original_sale=sale_client_basis(original_sale)
    )
    if isinstance(declaration, SalesDeclaration) and is_credit(record):
        optional.update(PAYMENT_BUCKETS)
    for name in type(declaration).model_fields:
        if name in optional or name == "form" or consumption and name == "id_type":
            continue
        if getattr(declaration, name) is None:
            issue("fiscal_fact_required", name)
    saved_identity = fact_value(record, "rnc")
    identity = (
        normalized_taxpayer_id(saved_identity) if declaration.id_type != "3" else saved_identity
    )
    own_buyer = (
        not purchase
        and saved_identity is not None
        and sale_buyer_identity(saved_identity, filer_identity) is None
    )
    if not consumption and own_buyer:
        issue("fiscal_sale_client_required", "rnc")
    elif not consumption:
        expected = COUNTERPARTY_ID_LENGTH.get(declaration.id_type)
        if (
            identity is None
            or expected
            and len(identity) != expected
            or identity
            and not any(c in "123456789" for c in identity)
        ):
            issue("fiscal_identity_required", "rnc")
        elif declaration.id_type == "3" and not valid_foreign_id(identity):
            issue("fiscal_identity_required", "rnc")
    values = declaration.model_dump()
    for name in ("itbis_perceived", "income_perceived"):
        if values[name] is not None and Decimal(values[name]) != 0:
            issue("fiscal_perception_regime_unsupported", name)
    for name, value in values.items():
        if isinstance(value, str) and any(c in value for c in "|\r\n\x00"):
            issue("fiscal_unsafe_field", name)
    if isinstance(declaration, PurchaseDeclaration):
        allows = ncf_kind(ncf)
        if (
            allows is not None
            and allows.filer_is_supplier
            and identity != normalized_taxpayer_id(filer_identity)
        ):
            issue("fiscal_supplier_must_match_filer", "rnc")
        if declaration.id_type == "3":
            issue("fiscal_identity_type_unsupported", "id_type")
        if record.kind in TYPE_KINDS["recibo"] and record.kind != (
            "refund" if is_credit(record) else "expense"
        ):
            # A credit note returns money; an invoice spends it. The
            # comprobante and the recorded money must say the same.
            issue("fiscal_direction_conflict", "kind")
        if (
            declaration.itbis_cost is not None
            and tax is not None
            and Decimal(declaration.itbis_cost) > Decimal(tax)
        ):
            issue("fiscal_itbis_cost_exceeds_tax", "itbis_cost")
        if (
            period_end is not None
            and declaration.paid_on is not None
            and declaration.paid_on > period_end
        ):
            issue("fiscal_payment_date_after_period", "paid_on")
        if declaration.paid_on is None and (
            declaration.income_withholding_type
            or any(
                Decimal(values[name] or "0") > 0
                for name in ("itbis_withheld", "income_withheld")
            )
        ):
            issue("fiscal_payment_date_required", "paid_on")
        if is_credit(record):
            original = originals.get(str(declaration.purchase_activity_id))
            if (
                not declaration.actual_refund
                or original is None
                or original.kind != "expense"
            ):
                issue("fiscal_credit_settlement_required", "purchase_activity_id")
            elif (
                normalized_ncf(declaration.modified_ncf)
                != normalized_ncf(
                    fact_value(original, "ecf") or fact_value(original, "ncf")
                )
                or normalized_taxpayer_id(fact_value(original, "rnc")) != identity
            ):
                issue("fiscal_credit_reference_conflict", "modified_ncf")
            elif not 0 <= (record.occurred_on - original.occurred_on).days <= 30:
                issue("fiscal_credit_tax_treatment_required", "occurred_on")
            elif (record.occurred_on.year, record.occurred_on.month) != (
                original.occurred_on.year,
                original.occurred_on.month,
            ):
                issue("fiscal_credit_original_reporting_required", "modified_ncf")
            elif not credit_original(
                fact_value(original, "ecf") or fact_value(original, "ncf")
            ):
                issue("fiscal_credit_original_unsupported", "modified_ncf")
            if declaration.payment_method != "06":
                issue("fiscal_credit_payment_code_required", "payment_method")
        elif is_debit(record):
            if normalized_ncf(declaration.modified_ncf) is None:
                issue("fiscal_credit_reference_conflict", "modified_ncf")
            if declaration.actual_refund or declaration.purchase_activity_id:
                issue("fiscal_credit_reference_not_applicable", "purchase_activity_id")
        elif (
            declaration.modified_ncf is not None
            or declaration.actual_refund
            or declaration.purchase_activity_id
        ):
            issue("fiscal_credit_reference_not_applicable", "modified_ncf")
    else:
        if ncf and not reportable_607(ncf):
            issue("fiscal_607_ecf_excluded", "ncf")
        if is_credit(record):
            modified = normalized_ncf(declaration.modified_ncf)
            original = original_sale
            if modified is None:
                issue("fiscal_credit_reference_conflict", "modified_ncf")
            elif original is None:
                issue("fiscal_credit_original_reporting_required", "modified_ncf")
            elif (
                fact_value(original, "rnc")
                if declaration.id_type == "3"
                else normalized_taxpayer_id(fact_value(original, "rnc"))
            ) != identity:
                issue("fiscal_credit_reference_conflict", "modified_ncf")
            elif not 0 <= (record.occurred_on - original.occurred_on).days <= 30:
                issue("fiscal_credit_tax_treatment_required", "occurred_on")
            elif (record.occurred_on.year, record.occurred_on.month) != (
                original.occurred_on.year,
                original.occurred_on.month,
            ):
                issue("fiscal_credit_original_reporting_required", "modified_ncf")
        if (
            declaration.billed_amount is not None
            and tax is not None
            and Decimal(declaration.billed_amount) < Decimal(tax)
        ):
            issue("fiscal_itbis_exceeds_billed_amount", "billed_amount")
        if declaration.withheld_on is None and any(
            Decimal(values[name] or "0") > 0
            for name in (
                "itbis_withheld_by_third_parties",
                "income_withheld_by_third_parties",
            )
        ):
            issue("fiscal_withholding_date_required", "withheld_on")
        if not is_credit(record) and (
            not any(values[name] is not None for name in PAYMENT_BUCKETS)
            or sum(amount_or_zero(values[name]) for name in PAYMENT_BUCKETS)
            != Decimal(record.amount)
        ):
            issue("fiscal_payment_total_conflict", "cash")
    split_mismatch = False
    if isinstance(declaration, PurchaseDeclaration):
        net = net_after_discount(record.facts, declaration)
        base = amount_or_zero(declaration.services_amount) + amount_or_zero(declaration.goods_amount)
        # A typed side has a hard ceiling. Older saved sums keep the cent tolerance.
        over_net = split_over_net(declaration, record.fiscal_overrides, net)
        if not issues and not over_net and net is not None:
            split_mismatch = not billed_is_net(declaration.services_amount, declaration.goods_amount, net)
            over_net = split_mismatch and base > 0 and base > Decimal(net)
        if over_net:
            issue("fiscal_split_over_net", "billed_amount")
        elif split_mismatch and base > 0 and all(
            side in (record.fiscal_overrides or ()) and getattr(declaration, side) is not None
            for side in AMOUNT_SIDES
        ):
            issue("fiscal_split_under_net", "billed_amount")
    else:
        base = amount_or_zero(declaration.billed_amount)
    if not issues:
        if isinstance(declaration, PurchaseDeclaration):
            if base <= 0:
                issue("fiscal_billed_amount_must_be_positive", "billed_amount")
            if split_mismatch:
                issue("fiscal_invoice_total_conflict", "amount")
        else:
            gross = sale_line_gross({**values, "itbis": tax})
            total = Decimal(record.amount)
            # A whole payment can absorb the cent without guessing a split.
            if not adds_up(total, gross) or (
                gross != total
                and not is_credit(record)
                and sale_payment(record.document_type, declaration, record.amount).form is None
            ):
                issue("fiscal_invoice_total_conflict", "amount")
        if base >= MONEY_LIMIT:
            issue("fiscal_amount_precision_or_limit", "billed_amount")
    return issues
