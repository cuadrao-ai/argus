"""Project source-owned facts without turning a document into a cash movement."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from loguru import logger
from pydantic import TypeAdapter

from argus.domain.business.amount_inheritance import APPROVED, inheritance_state
from argus.domain.business.contracts.dgii import PurchaseDeclaration, SalesDeclaration
from argus.domain.business.contracts.dossier import AccountChoice, DetailReadiness
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    Known,
    fiscal_inclusion,
    is_personal,
    is_sin_comprobante,
    personal_mark_admits,
)
from argus.domain.business.dgii_codes import EXPENSE_TYPES, PAYMENT_FORMS
from argus.domain.business.dgii_export import LineAssessment
from argus.domain.business.dgii_line import (
    confirmed_declaration,
    missing_items,
    unanswered,
)
from argus.domain.business.dgii_validation import (
    FiscalRecord,
    fact_value,
    is_credit,
    record_issues,
    sale_client_basis,
)
from argus.domain.business.document_type import SALE, direction
from argus.domain.business.fiscal_identity import (
    client_required,
    identity_digits,
    ncf_code,
    normalized_ncf,
    normalized_taxpayer_id,
    valid_foreign_id,
)
from argus.domain.business.missing_reasons import DETAIL_MISSING, REASONS, registered
from argus.domain.business.purchase_review import (
    kept_off_606_purchase,
    net_after_discount,
    net_amount,
)
from argus.domain.business.receipts import record_title
from argus.domain.business.reporting_columns import missing_columns
from argus.domain.business.reporting_query import DgiiChoice, Purchase606, ReportRecord
from argus.domain.business.review_flags import review_flags
from argus.domain.ingestion.reconcile.model import ImportEvent

if TYPE_CHECKING:
    from argus.domain.business.reporting_store import RecordedRecord, ReportSource


@dataclass(frozen=True)
class DraftState:
    event: ImportEvent
    facts: BusinessFacts
    fiscal: FiscalRecord
    blockers: tuple[str, ...]
    technical_state: str | None
    sources: tuple[ReportSource, ...]
    dependency_fingerprint: str
    original_filename: str | None = None


def value(facts: BusinessFacts, name: str) -> Any:
    fact = getattr(facts, name)
    return fact.value if isinstance(fact, Known) else None


def _choice(names: dict[str, str], code: str | None) -> DgiiChoice | None:
    return DgiiChoice(code=code, label=names[code]) if code else None


def current_marks(approved: FiscalRecord, draft: BusinessFacts | None) -> BusinessFacts:
    """The Personal mark and the 606 answer change after approval; every reader
    takes them from the draft as it stands now, or the approved facts without one."""

    return draft if draft is not None else approved.facts


def purchase_606(approved: FiscalRecord, marks: BusinessFacts) -> Purchase606 | None:
    """The 606 answers the export would carry for this record, from the same
    declaration and admission rules, so Registros and the DGII summary never disagree.
    A suggested tipo de gasto nobody confirmed counts as missing, as in the export.
    A consumer purchase (``kept_off_606_purchase``) has none: the 606 never lists it."""

    found = direction(approved.document_type)
    admitted = personal_mark_admits(
        is_personal(marks), fiscal_inclusion(marks), sale=False
    )
    if (
        found is None
        or found.family != "purchase"
        or not admitted
        or is_sin_comprobante(approved.facts)
        or kept_off_606_purchase(approved.document_type, approved.facts)
    ):
        return None
    declaration = confirmed_declaration(approved)
    purchase = declaration if isinstance(declaration, PurchaseDeclaration) else None
    return Purchase606(
        expense_type=_choice(EXPENSE_TYPES, purchase.category if purchase else None),
        payment_form=_choice(
            PAYMENT_FORMS, purchase.payment_method if purchase else None
        ),
    )


def _credit(
    record: FiscalRecord, originals: dict[str, FiscalRecord], filer_identity: str | None
) -> tuple[str, FiscalRecord | None]:
    """A credit note's adjustment, known once the document it returns is
    linked and the line is clean, and that original."""

    declaration = confirmed_declaration(record)
    original = None
    if isinstance(declaration, PurchaseDeclaration):
        original = originals.get(str(declaration.purchase_activity_id))
    elif isinstance(declaration, SalesDeclaration):
        matches = [
            item
            for item in originals.values()
            if direction(item.document_type) is SALE
            and not is_credit(item)
            and normalized_ncf(fact_value(item, "ncf"))
            == normalized_ncf(declaration.modified_ncf)
        ]
        if len(matches) == 1:
            original = matches[0]
    issues = record_issues(record, originals, filer_identity=filer_identity)
    invalid_reference = any(
        issue["code"]
        in (
            "fiscal_credit_reference_conflict",
            "fiscal_credit_settlement_required",
            "fiscal_declaration_missing",
        )
        for issue in issues
    )
    linked = original is not None and not invalid_reference
    return "known" if linked and not issues else "unknown", original


def project(
    recorded: RecordedRecord,
    draft: DraftState | None,
    originals: dict[str, FiscalRecord],
    filer_identity: str | None,
    accounts: tuple[AccountChoice, ...] = (),
) -> ReportRecord:
    """One Registros row for one recorded money row, read with the approved
    facts and, when a draft backs it, that draft's current marks and blockers."""

    approved = recorded.approved
    facts = approved.facts
    marks = current_marks(approved, draft.facts if draft else None)
    activity = json.loads(recorded.activity_json)
    settled = bool(
        approved.draft_id
        and draft
        and draft.event.state == "accepted"
        and draft.event.accept_key
        and draft.event.activity_id == recorded.row.activity_id
    )
    sources = draft.sources if draft else recorded.sources
    fiscal_number = normalized_ncf(
        fact_value(approved, "ecf") or fact_value(approved, "ncf")
    )
    document_backed = (
        any(
            source.kind == "attachment" and not source.supporting_only
            for source in sources
        )
        or fiscal_number is not None
        or value(facts, "receipt_state") in ("fiscal_receipt", "informal_receipt")
    )
    report_date = (
        value(facts, "occurred_on") if document_backed else recorded.row.occurred_on
    )
    currency = value(facts, "currency") if document_backed else recorded.row.currency
    gross = value(facts, "amount") if document_backed else str(activity["amount"])
    found = direction(approved.document_type)
    family = found.family if found else None
    document_kind = "credit_note" if is_credit(approved) else "unknown"
    adjustment = None
    credit_original = None
    if document_kind == "credit_note":
        adjustment, credit_original = _credit(approved, originals, filer_identity)
    technical = draft.technical_state if draft else None
    blocked = draft.blockers if draft else ()
    if settled:
        blocked = tuple(code for code in blocked if code != "business_draft_not_open")
    elif draft:
        technical = technical or "approval_provenance_unavailable"
    effect = "unknown" if technical else recorded.row.effect
    if technical:
        stage = None
    elif blocked:
        stage = "needs_review"
    elif (
        currency is not None
        and gross is not None
        and report_date is not None
        and effect == "known"
        and adjustment in (None, "known")
    ):
        stage = "ready_for_export"
    else:
        stage = None
        technical = "report_effect_incomplete"
    funding = value(facts, "funding")
    funding_key = (
        "owner_funds"
        if funding and funding.kind == "owner_funds"
        else "account:" + str(funding.account_id)
        if funding
        else None
    )
    if draft is None:
        funding_key = activity.get("funding") or (
            "account:" + str(activity["legs"][0]["account_id"])
            if activity.get("legs")
            else None
        )
    account = next(
        (account for account in accounts if funding_key == "account:" + str(account.id)),
        None,
    )
    saved_identity = fact_value(approved, "rnc")
    identity = normalized_taxpayer_id(saved_identity)
    # A sale's fiscal identity is the buyer; an issuer is never a customer.
    # Two numbers with no normalized form are not the same number.
    if (
        found is SALE
        and identity is not None
        and identity == normalized_taxpayer_id(filer_identity)
    ):
        identity = saved_identity = None
    payload = {
        "recorded": recorded,
        "draft": draft.dependency_fingerprint if draft else None,
        "credit_original": credit_original,
    }
    dependency = hashlib.sha256(
        json.dumps(
            TypeAdapter(object).dump_python(payload, mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    purchase = purchase_606(approved, marks)
    declaration = confirmed_declaration(approved)
    purchase_amounts = (
        declaration
        if purchase is not None and isinstance(declaration, PurchaseDeclaration)
        else None
    )
    net = net_amount(facts, declaration, total=gross)
    mismatch = next(
        (
            flag
            for flag in review_flags(facts, declaration=declaration)
            if flag.code == "amounts_mismatch"
        ),
        None,
    )
    counterparty = value(facts, "counterparty") or (activity.get("note") if not draft else None)
    return ReportRecord(
        row_id=f"draft:{draft.event.id}"
        if draft
        else f"activity:{recorded.row.activity_id}",
        draft_id=draft.event.id if draft else None,
        linked_activity_ids=(recorded.row.activity_id,),
        revision=draft.event.version if draft else recorded.row.revision,
        report_date=report_date,
        date_basis="document_issue" if document_backed else "activity_effective",
        family=family,
        stage=stage,
        technical_state=technical,
        workflow_blockers=blocked,
        currency=currency,
        gross_amount=gross,
        net_amount=net_after_discount(facts, declaration, total=gross),
        net_amount_source=net.source,
        amounts_difference=mismatch.difference if mismatch else None,
        inheritance=inheritance_state(facts, declaration, approved.fiscal_overrides, APPROVED),
        itbis_amount=value(facts.fiscal, "itbis") if facts.fiscal else None,
        goods_amount=purchase_amounts.goods_amount if purchase_amounts else None,
        services_amount=purchase_amounts.services_amount if purchase_amounts else None,
        recorded_amount=str(activity["amount"]),
        recorded_currency=recorded.row.currency,
        money_kind=recorded.row.kind,
        money_effect=effect,
        adjustment_effect=adjustment,
        title=record_title(
            draft.facts.counterparty.value if draft else counterparty,
            draft.original_filename if draft else None,
        ),
        counterparty=counterparty,
        counterparty_key=identity,
        counterparty_id=identity_digits(saved_identity) or saved_identity,
        category_key=activity.get("category_id") or "uncategorized",
        funding_key=funding_key,
        funding_label=account.nickname if account else None,
        funding_kind=account.type
        if account
        else "owner_funds"
        if funding_key == "owner_funds"
        else None,
        personal=is_personal(marks),
        include_606=fiscal_inclusion(marks),
        dgii_606=purchase,
        document_kind=document_kind,
        fiscal_classification=ncf_code(fiscal_number)
        if fiscal_number
        else "no_comprobante"
        if value(facts, "receipt_state") == "no_receipt"
        else "unknown",
        fiscal_number=fact_value(approved, "ecf") or fact_value(approved, "ncf"),
        document_identifiers=(fiscal_number,) if fiscal_number else (),
        # Only a saved note: the draft's and the activity's `note` hold the merchant.
        note=draft.event.resolution.get("current_note") if draft else None,
        settlement_status=recorded.settlement.status if recorded.settlement else None,
        dependency_fingerprint=dependency,
    )


# Fiscal reasons keep missing_items' order; distinct blocker reasons follow
# in this table's order. Account details have no separate word in Registros.
BLOCKER_REASON = {
    "possible_duplicate": "duplicate",
    "fact_required": DETAIL_MISSING,
    "activity_kind_unsupported": DETAIL_MISSING,
    "business_funding_unsupported": DETAIL_MISSING,
    "business_record_not_found": DETAIL_MISSING,
    "import_currency_mismatch": DETAIL_MISSING,
    "account_ineligible": DETAIL_MISSING,
    "business_category_unsupported": DETAIL_MISSING,
    "amount_positive_required": DETAIL_MISSING,
    "business_allocation_unsupported": DETAIL_MISSING,
    "business_questions_unresolved": DETAIL_MISSING,
    "business_draft_not_open": DETAIL_MISSING,
}
registered(BLOCKER_REASON.values())


def readiness(
    row: ReportRecord, assessment: LineAssessment | None
) -> tuple[bool, tuple[str, ...]]:
    """Current data completeness, independent of export history and rate holds.
    Each family counts the answers its form needs and lacks (``unanswered``)."""

    answers = frozenset(unanswered(assessment.record) if assessment else ())
    if row.family == "sale":
        number = normalized_ncf(row.fiscal_number)
        record = assessment.record if assessment else None
        declaration = confirmed_declaration(record) if record else None
        foreign_buyer = (
            record is not None
            and isinstance(declaration, SalesDeclaration)
            and declaration.id_type == "3"
            and valid_foreign_id(fact_value(record, "rnc"))
        )
        gaps = {
            "missing_date": row.report_date is None,
            "missing_ncf": number is None,
            "missing_rnc": number is not None
            and row.counterparty_key is None
            and not foreign_buyer
            and client_required(
                number,
                row.gross_amount,
                original_sale=sale_client_basis(
                    assessment.sale_original if assessment else None
                ),
            ),
        }
        missing = tuple(code for code in REASONS if gaps.get(code) or code in answers)
        return not missing, missing

    missing: tuple[str, ...] = ()
    if assessment is not None and assessment.issues is not None:
        complete = (
            assessment.readiness_issues
            if assessment.readiness_issues is not None
            else assessment.issues
        )
        issues = [
            issue for issue in complete if issue["code"] != "fiscal_conversion_required"
        ]
        if issues or not complete:
            missing = missing_items(assessment.record, issues)
    missing = tuple(code for code in REASONS if code in {*missing, *answers})
    missing += tuple(
        reason
        for blocker, reason in BLOCKER_REASON.items()
        if blocker in row.workflow_blockers
    )
    for blocker in dict.fromkeys(row.workflow_blockers):
        if blocker not in BLOCKER_REASON:
            logger.warning("Unmapped reporting blocker {}: {}", blocker, DETAIL_MISSING)
            missing += (DETAIL_MISSING,)
    if row.technical_state:
        missing += (DETAIL_MISSING,)
    missing = tuple(dict.fromkeys(missing))
    return not missing, missing


def with_export_verdicts(
    rows: tuple[ReportRecord, ...],
    verdicts: dict[str, LineAssessment],
) -> tuple[ReportRecord, ...]:
    """Each row's stage and fiscal data follow its current verdict."""

    def judged(row: ReportRecord) -> ReportRecord:
        identifier = row.linked_activity_ids[0]
        assessment = verdicts.get(identifier)
        ready, missing = readiness(row, assessment)
        detail = DetailReadiness.from_codes(missing)
        row = row.model_copy(
            update={
                "ready": ready,
                "missing": detail.missing,
                "reasons": detail.reasons,
                "missing_fields": missing_columns(missing, row.family),
            }
        )
        if row.stage != "ready_for_export":
            return row
        if assessment is not None:
            row = row.model_copy(
                update={
                    "fiscal_data": "complete" if assessment.missing is None else "missing"
                }
            )
        if assessment is None:
            return row
        missing = assessment.missing
        if missing is None:
            return row.model_copy(update={"export_line": True})
        return row.model_copy(
            update={
                "stage": "needs_fiscal_data",
                "export_missing": missing[0],
                "export_missing_several": len(missing) > 1,
            }
        )

    return tuple(judged(row) for row in rows)
