"""Project source-owned facts without turning a document into a cash movement."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from argus.domain.business.amount_inheritance import APPROVED, inheritance_state
from argus.domain.business.contracts.dgii import PurchaseDeclaration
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
from argus.domain.business.dgii_line import confirmed_declaration
from argus.domain.business.dgii_validation import (
    FiscalRecord,
    fact_value,
    is_credit,
)
from argus.domain.business.document_type import SALE, direction
from argus.domain.business.fiscal_identity import (
    identity_digits,
    ncf_code,
    normalized_ncf,
    normalized_taxpayer_id,
)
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
    standing = LineAssessment.projection(
        approved,
        originals,
        filer_identity,
        technical=draft.technical_state if draft else None,
        blocked=draft.blockers if draft else (),
        has_draft=draft is not None,
        settled=settled,
        currency=currency,
        gross=gross,
        report_date=report_date,
        recorded_effect=recorded.row.effect,
    )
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
        "credit_original": standing.credit_original,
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
        stage=standing.stage,
        technical_state=standing.technical,
        workflow_blockers=standing.blocked,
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
        money_effect=standing.effect,
        adjustment_effect=standing.adjustment,
        title=record_title(
            draft.facts.counterparty.value if draft else counterparty,
            draft.original_filename if draft else None,
        )["title"],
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
        if is_sin_comprobante(facts)
        else "unknown",
        fiscal_number=fact_value(approved, "ecf") or fact_value(approved, "ncf"),
        document_identifiers=(fiscal_number,) if fiscal_number else (),
        # Only a saved note: the draft's and the activity's `note` hold the merchant.
        note=draft.event.resolution.get("current_note") if draft else None,
        settlement_status=recorded.settlement.status if recorded.settlement else None,
        dependency_fingerprint=dependency,
    )


def readiness(
    row: ReportRecord, assessment: LineAssessment | None
) -> tuple[bool, tuple[str, ...]]:
    return LineAssessment.data_readiness(row, assessment)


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
                    "fiscal_data": "complete" if assessment.can_export else "missing"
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
