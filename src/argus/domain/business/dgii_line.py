from __future__ import annotations

from collections.abc import Callable
from datetime import date
from functools import lru_cache

from loguru import logger

from argus.domain.business import fiscal_identity
from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
    PurchaseDeclaration,
    SalesDeclaration,
    amount_or_zero,
    printed_date,
)
from argus.domain.business.dgii_606_rules import RULES
from argus.domain.business.dgii_columns import PAYMENT_BUCKETS
from argus.domain.business.dgii_validation import (
    FiscalRecord,
    fact_value,
    is_credit,
)
from argus.domain.business.document_type import PURCHASE, SALE, direction
from argus.domain.business.fiscal_identity import (
    identity_digits,
    ncf_kind,
    normalized_ncf,
)
from argus.domain.business.missing_reasons import (
    DETAIL_MISSING,
    REASONS,
    registered,
    words,
)
from argus.domain.business.purchase_review import stated_id_type
from argus.domain.business.review_flags import NumberWitness, ncf_type_flag
from argus.domain.business.rnc_registry import RncRecord, RncRegistry

# Missing values in these 606 fields are valid and export as zero.
REQUIRED_ZERO_606 = frozenset({"itbis_withheld", "income_withheld"})

COPY = {
    "fiscal_identity_length": {
        "es": "El RNC debe tener 9 dígitos (empresa) u 11 (cédula).",
        "en": "An RNC has 9 digits and a cédula has 11.",
    },
    "fiscal_identity_check_digit": {
        "es": "No se puede exportar hasta corregir el RNC.",
        "en": "The check digit does not match.",
    },
    "fiscal_ncf_malformed": {
        "es": "El NCF no tiene el formato de la serie B o E.",
        "en": "The NCF does not match the B-series or E-series format.",
    },
    "fiscal_withholding_payment_date_required": {
        "es": "Agrega la fecha de pago para registrar una retención.",
        "en": "Add the payment date to record a withholding.",
    },
    "fiscal_b01_rnc_required": {
        "es": "Un comprobante B01 necesita el RNC del suplidor.",
        "en": "A B01 needs the supplier RNC.",
    },
    "rnc_unverified": {
        "es": "Todavía no lo hemos verificado con la DGII.",
        "en": "We have not verified it with the DGII yet.",
    },
}


#: The reason for each issue raised outside the 606 rule table. A rule in the
#: table carries its own. An issue outside both reads as DETAIL_MISSING.
ISSUE_REASON = {
    ("fiscal_declaration_missing", "declaration"): "expense_type_missing",
    ("fiscal_fact_required", "category"): "expense_type_missing",
    ("fiscal_fact_required", "income_type"): "income_type_missing",
    ("fiscal_fact_required", "itbis"): "missing_itbis",
    ("fiscal_identity_required", "rnc"): "invalid_rnc",
    ("fiscal_identity_length", "rnc"): "invalid_rnc",
    ("fiscal_b01_rnc_required", "rnc"): "missing_rnc",
    ("fiscal_sale_client_required", "rnc"): "missing_rnc",
    ("fiscal_identity_check_digit", "rnc"): "invalid_rnc",
    ("fiscal_ncf_malformed", "ncf"): "invalid_ncf",
    ("fiscal_ncf_unsupported", "ncf"): "invalid_ncf",
    ("fiscal_ncf_unsupported", "modified_ncf"): "modified_ncf_invalid",
    ("fiscal_activity_revision_changed", "occurred_on"): "missing_date",
    ("fiscal_fact_required", "ncf"): "missing_ncf",
    ("fiscal_fact_required", "payment_method"): "payment_method_missing",
    ("fiscal_payment_date_required", "paid_on"): "payment_date_missing",
    ("fiscal_withholding_payment_date_required", "paid_on"): "payment_date_missing",
    ("fiscal_duplicate_document", "ncf"): "duplicate_document",
    ("fiscal_supplier_must_match_filer", "rnc"): "own_rnc_required",
    ("fiscal_billed_amount_must_be_positive", "billed_amount"): "billed_amount_zero",
    ("fiscal_split_over_net", "billed_amount"): "fiscal_split_over_net",
    ("fiscal_split_under_net", "billed_amount"): "fiscal_split_under_net",
    ("fiscal_invoice_total_conflict", "amount"): "amounts_mismatch",
    ("fiscal_payment_total_conflict", "cash"): "amounts_mismatch",
    ("fiscal_itbis_cost_exceeds_tax", "itbis_cost"): "itbis_cost_over_itbis",
    ("fiscal_itbis_exceeds_billed_amount", "billed_amount"): "itbis_over_limit",
    ("fiscal_payment_date_after_period", "paid_on"): "payment_after_month",
    ("fiscal_credit_settlement_required", "purchase_activity_id"): "credit_note_reference",
    ("fiscal_credit_reference_conflict", "modified_ncf"): "credit_note_reference",
    ("fiscal_credit_tax_treatment_required", "occurred_on"): "credit_note_too_late",
    ("fiscal_credit_original_reporting_required", "modified_ncf"): "credit_note_reference",
    ("fiscal_credit_original_unsupported", "modified_ncf"): "credit_note_reference",
    ("fiscal_credit_payment_code_required", "payment_method"): "credit_note_payment_form",
    ("fiscal_credit_reference_not_applicable", "modified_ncf"): "modified_ncf_not_allowed",
    (
        "fiscal_credit_reference_not_applicable",
        "purchase_activity_id",
    ): "modified_ncf_not_allowed",
}
registered((*ISSUE_REASON.values(), *(rule.message_key for rule in RULES)))


#: The issues that hold a purchase's 606 line with no Forma de Pago: the field
#: is blank, or the record has no declaration to hold it.
PAYMENT_FORM_ISSUES = frozenset(
    {
        ("fiscal_fact_required", "payment_method"),
        ("fiscal_declaration_missing", "declaration"),
    }
)


@lru_cache(maxsize=128)
def _warn_unnamed(code: str, field: str | None) -> None:
    logger.warning("Unmapped fiscal issue {} on {}: {}", code, field, DETAIL_MISSING)


def missing_items(record: FiscalRecord, issues: list[dict]) -> tuple[str, ...]:
    """Every named fix the record needs, in the registry's order, or DETAIL_MISSING."""
    absent = identity_digits(fact_value(record, "rnc")) is None
    side = direction(record.document_type)
    found = set()
    for issue in issues:
        pair = issue["code"], issue["field"]
        if pair == ("fiscal_declaration_missing", "declaration") and side is SALE:
            pair = "fiscal_fact_required", "income_type"
        key = issue.get("message_key") or ISSUE_REASON.get(pair)
        if side is PURCHASE and key in {
            "amounts_mismatch", "missing_itbis",
        }:
            # Keep the 606's existing reasons for these shared issue pairs.
            key = None
        if pair == ("fiscal_payment_total_conflict", "cash") and (
            "payment_method_missing" in unanswered(record)
        ):
            key = "payment_method_missing"
        if key not in REASONS:
            _warn_unnamed(issue["code"], issue["field"])
            continue
        found.add("missing_rnc" if key == "invalid_rnc" and absent else key)
    known = tuple(code for code in REASONS if code in found)
    return known or (DETAIL_MISSING,)


def reason(code: str, locale: str = "es") -> str:
    return COPY[code][locale]


def _said(code: str) -> dict:
    return {"reason": reason(code, "es"), "reason_en": reason(code, "en")}


def _missing_said(code: str) -> dict:
    return {"reason": words(code, "es-419"), "reason_en": words(code, "en")}


def _dated(record: RncRecord, locale: str) -> str:
    estado = record.status
    if record.file_date is None:
        filed = ""
    else:
        filed = printed_date(record.file_date)
    if locale == "en":
        if filed:
            return f"The DGII lists this RNC as «{estado}» in the register of {filed}."
        return f"The DGII lists this RNC as «{estado}»."
    if filed:
        return f"La DGII lista este RNC como «{estado}» en el registro del {filed}."
    return f"La DGII lista este RNC como «{estado}»."


def confirmed_declaration(record: FiscalRecord):
    """The declaration the record's form reads. Data saved for the other form
    is no declaration of this record, a suggested tipo de gasto nobody
    confirmed counts as missing, and a purchase's Tipo Id is the one its RNC
    states now."""

    declaration = record.declaration
    found = direction(record.document_type)
    if declaration is None or found is None or declaration.form != found.form:
        return None
    declaration = stated_id_type(record.facts, declaration)
    if isinstance(declaration, PurchaseDeclaration) and declaration.category_suggested:
        return declaration.model_copy(update={"category": None})
    return declaration


def _paid(record: FiscalRecord, declaration: SalesDeclaration) -> bool:
    """A sale's Forma de pago is the 607 bucket that holds it. A credit note
    takes none."""

    return is_credit(record) or any(
        getattr(declaration, name) is not None for name in PAYMENT_BUCKETS
    )


Answered = Callable[[FiscalRecord, DgiiDeclaration], bool]
#: The answers a person gives on each form for the record to be complete, by
#: the reason a missing one names.
REQUIRED_ANSWERS: dict[str, tuple[tuple[str, Answered], ...]] = {
    "606": (
        ("expense_type_missing", lambda _, declaration: declaration.category is not None),
        (
            "payment_method_missing",
            lambda _, declaration: declaration.payment_method is not None,
        ),
        # Servicios or Bienes: no side was suggested or typed.
        (
            "billed_amount_zero",
            lambda _, declaration: declaration.services_amount is not None
            or declaration.goods_amount is not None,
        ),
    ),
    "607": (
        (
            "income_type_missing",
            lambda _, declaration: declaration.income_type is not None,
        ),
        ("payment_method_missing", _paid),
    ),
}


def qr_hold(record: FiscalRecord) -> dict | None:
    """The issue that holds a purchase whose receipt QR says another
    comprobante type than its number (``review_flags.ncf_type_flag``). It is
    judged before anything the number's own type decides: while it stands the
    record is on no 606 line, owes no 606 answer and is not a consumer
    purchase kept off the 606, so «NCF con error» is its one reason."""

    if direction(record.document_type) is not PURCHASE:
        return None
    number = fact_value(record, "ecf") or fact_value(record, "ncf")
    contradicted = ncf_type_flag(number, NumberWitness(qr=record.dgii_qr))
    if contradicted is None or not contradicted.confirm:
        return None
    return {
        "code": "fiscal_ncf_type_differs",
        "activity_id": record.activity_id,
        "field": "ncf",
        "message_key": "invalid_ncf",
    }


def unanswered(record: FiscalRecord) -> tuple[str, ...]:
    """The reasons for every answer the record's form needs and lacks. A record
    with no declaration for its form lacks them all; one on no form, or held
    by its QR (``qr_hold``), needs none."""

    found = direction(record.document_type)
    if found is None or qr_hold(record) is not None:
        return ()
    declaration = confirmed_declaration(record)
    return tuple(
        code
        for code, answered in REQUIRED_ANSWERS[found.form]
        if declaration is None or not answered(record, declaration)
    )


def _reject(record: FiscalRecord, code: str, field: str) -> dict:
    return {
        "code": code,
        "activity_id": record.activity_id,
        "field": field,
        **_said(code),
    }


def hard_rejects(record: FiscalRecord, registry: RncRegistry) -> list[dict]:
    declaration = confirmed_declaration(record)
    if not isinstance(declaration, PurchaseDeclaration):
        return []
    digits = identity_digits(fact_value(record, "rnc"))
    number = normalized_ncf(fact_value(record, "ecf") or fact_value(record, "ncf"))
    presented = fact_value(record, "ecf") or fact_value(record, "ncf")
    issues = []
    verdict = fiscal_identity.taxpayer_id_validity(digits, registry)
    if verdict == "length":
        issues.append(_reject(record, "fiscal_identity_length", "rnc"))
    elif verdict == "check_digit":
        issues.append(_reject(record, "fiscal_identity_check_digit", "rnc"))
    if presented and number is None:
        issues.append(_reject(record, "fiscal_ncf_malformed", "ncf"))
    withheld = amount_or_zero(declaration.itbis_withheld) + amount_or_zero(
        declaration.income_withheld
    )
    if withheld > 0 and declaration.paid_on is None:
        issues.append(
            _reject(record, "fiscal_withholding_payment_date_required", "paid_on")
        )
    allows = ncf_kind(number)
    if allows is not None and allows.rnc_required and not digits:
        issues.append(_reject(record, "fiscal_b01_rnc_required", "rnc"))
    return issues


def _warning(record: FiscalRecord, code: str, **said) -> dict:
    return {"code": code, "line": record.activity_id, **said}


def line_review(record: FiscalRecord, registry: RncRegistry) -> tuple[dict, list[dict]]:
    """The register's answer for the line's counterparty RNC, the supplier of
    a purchase or the client of a sale, and the line's warnings. A record
    with no declaration for its form has no line to review."""

    declaration = confirmed_declaration(record)
    if declaration is None:
        return {}, []
    digits = identity_digits(fact_value(record, "rnc"))
    found = registry.lookup(digits) if digits else None
    if found is None:
        status = "sin_verificar"
        name = trade_name = estado = None
        file_date = None
    elif found.verification == "verificado":
        status = "verificado"
        name, trade_name, estado, file_date = (
            found.name,
            found.trade_name,
            found.status,
            found.file_date,
        )
    else:
        status = "no_activo"
        name, trade_name, estado, file_date = (
            found.name,
            found.trade_name,
            found.status,
            found.file_date,
        )
    check = {
        "line": record.activity_id,
        "status": status,
        "name": name,
        "trade_name": trade_name,
        "estado": estado,
        "file_date": file_date.isoformat() if isinstance(file_date, date) else None,
    }
    warnings = []
    if status == "sin_verificar" and digits:
        warnings.append(_warning(record, "rnc_unverified", **_said("rnc_unverified")))
    elif status == "no_activo" and found is not None:
        text = _dated(found, "es")
        english = _dated(found, "en")
        warnings.append(
            _warning(
                record,
                "rnc_inactive",
                reason=text,
                reason_en=english,
                estado=found.status,
                file_date=check["file_date"],
                trade_name=found.trade_name,
                name=found.name,
            )
        )
    warnings.extend(
        _warning(record, code, **_missing_said(code)) for code in unanswered(record)
    )
    return check, warnings
