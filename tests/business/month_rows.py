"""Inicio's month as ``month_close_store.read_month`` builds it, and Registros'
totals for the same records, from records run through the Registros
projection with no database."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from uuid import UUID

from argus.domain.business.contracts.dgii import PurchaseDeclaration
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    WholeBusinessShare,
)
from argus.domain.business.dgii_columns import COLUMNS
from argus.domain.business.dgii_validation import FiscalRecord, credit_note
from argus.domain.business.month_close import (
    MonthDocument,
    Settlement,
    month_period,
    to_minor,
)
from argus.domain.business.month_close_store import month_close, month_view
from argus.domain.business.reporting import ReportRow
from argus.domain.business.reporting_preferences import Period, ReportFilters
from argus.domain.business.reporting_projection import project
from argus.domain.business.reporting_query import ReportRecord
from argus.domain.business.reporting_store import RecordedRecord, ReportSource
from argus.domain.recording.currency import format_minor_units

from tests.business.test_business_reporting_query import run

NOW = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)
SOURCE = UUID(int=2876)
SPACE = "space-a"


def known(value: object) -> Known:
    return Known(value=value, origin="member_set", source_ids=(SOURCE,))


def _declaration(payment_form: str) -> PurchaseDeclaration:
    return PurchaseDeclaration.model_validate(
        dict.fromkeys(
            (
                "id_type",
                "modified_ncf",
                "selective_tax",
                "other_taxes",
                "legal_tip",
                "category",
                "paid_on",
                "services_amount",
                "goods_amount",
                "itbis_withheld",
                "itbis_proportionality",
                "itbis_cost",
                "itbis_perceived",
                "income_withholding_type",
                "income_withheld",
                "income_perceived",
            )
        )
        | {"form": "606", "payment_method": payment_form}
    )


def approved(document: MonthDocument) -> FiscalRecord:
    """The approved record a month-close line describes: a Venta for an
    invoice, a receipt for a purchase, a receipt credit note as a refund."""

    currency = document.currency
    number = document.ecf or document.ncf
    sale = document.role == "invoice"
    kind = "income" if sale else "refund" if credit_note(number) else "expense"
    fiscal = {
        name: known(value)
        for name, value in {
            "rnc": document.rnc,
            "ncf": document.ncf,
            "ecf": document.ecf,
            "itbis": None
            if document.itbis_minor is None
            else format_minor_units(document.itbis_minor, currency),
            "include_606": document.include_606,
        }.items()
        if value is not None
    }
    amount = format_minor_units(document.total_minor, currency)
    stated = {
        "kind": kind,
        "amount": amount,
        "currency": currency,
        "occurred_on": document.occurred_on,
        "counterparty": document.counterparty,
        "receipt_state": "informal_receipt"
        if document.sin_comprobante
        else "fiscal_receipt",
        "business_share": WholeBusinessShare(
            kind="none" if document.personal else "all"
        ),
        "net_amount": None
        if document.net_amount_minor is None
        else format_minor_units(document.net_amount_minor, currency),
    }
    facts = BusinessFacts(
        **{name: known(value) for name, value in stated.items() if value is not None},
        fiscal=FiscalFacts(**fiscal) if fiscal else None,
    )
    return FiscalRecord(
        activity_id=document.activity_id,
        activity_revision=1,
        draft_id="",
        approved_revision=1,
        occurred_on=document.occurred_on,
        amount=amount,
        currency=currency,
        kind=kind,
        document_type="venta" if sale else "recibo",
        facts=facts,
        declaration=None
        if document.payment_form is None
        else _declaration(document.payment_form),
        source_ids=(),
        personal=document.personal,
        include_606=document.include_606,
        due_on=document.due_on,
    )


def recorded(
    item: FiscalRecord | MonthDocument, settlement: Settlement | None = None
) -> RecordedRecord:
    """One recorded record as ``reporting_store`` reads it, with the document
    file it was accepted from. A month-close line brings its own settlement."""

    if isinstance(item, MonthDocument):
        settlement = Settlement(item.status, item.settled_on, item.payment_method)
        item = approved(item)
    return RecordedRecord(
        row=ReportRow(
            item.activity_id,
            1,
            item.occurred_on,
            item.kind,
            item.currency,
            to_minor(item.amount, item.currency),
            "known",
        ),
        activity_json=json.dumps({"amount": item.amount}),
        approved=item,
        settlement=settlement,
        sources=(
            ReportSource(source_id=str(SOURCE), linked=True, kind="attachment"),
        ),
    )


def rows(
    items: Iterable[FiscalRecord | MonthDocument | RecordedRecord],
) -> tuple[tuple[RecordedRecord, ...], tuple[ReportRecord, ...]]:
    """The recorded records and their Registros rows."""

    held = tuple(
        item if isinstance(item, RecordedRecord) else recorded(item) for item in items
    )
    originals = {record.approved.activity_id: record.approved for record in held}
    return held, tuple(project(record, None, originals, None) for record in held)


def inicio(
    items: Iterable[FiscalRecord | MonthDocument | RecordedRecord],
    month: str = "2026-10",
    *,
    forms: Mapping[str, str] | None = None,
    no_payment_form: frozenset[str] = frozenset(),
    missing: Mapping[str, Sequence[str]] | None = None,
    settlement: bool = True,
    bandeja: Mapping[str, int] | None = None,
) -> dict:
    """The month close ``read_month`` answers for these records."""

    held, projected = rows(items)
    documents, money, readiness = month_view(held, projected, month, NOW, SPACE)
    return month_close(
        month,
        NOW.date(),
        documents,
        money,
        dict(forms or dict.fromkeys(COLUMNS, "no_operations")),
        no_payment_form=no_payment_form,
        missing=missing,
        settlement=settlement,
        bandeja=bandeja,
        readiness=readiness,
    )


def block(month: dict, currency: str = "DOP") -> dict:
    """One currency's block of a month close."""

    [found] = [item for item in month["currencies"] if item["currency"] == currency]
    return found


def registros(
    items: Iterable[FiscalRecord | MonthDocument | RecordedRecord],
    month: str = "2026-10",
) -> dict[tuple[str, str], tuple[int, int]]:
    """What Registros' cards count for the month, by currency and kind: the
    known amount before ITBIS and the known ITBIS. A kind with neither is left
    out."""

    start, end = month_period(month)
    _held, projected = rows(items)
    answer = run(
        projected,
        ReportFilters(period=Period(kind="custom", from_date=start, to_date=end)),
    )
    found: dict[tuple[str, str], list[int]] = {}
    for total in answer.totals:
        if total.basis == "document_net_family_amount":
            found.setdefault((total.currency, total.kind), [0, 0])[0] = (
                total.known_amount_minor
            )
    for total in answer.fiscal_totals:
        if total.basis == "itbis":
            found.setdefault((total.currency, total.kind), [0, 0])[1] = (
                total.known_amount_minor
            )
    return {key: (net, tax) for key, (net, tax) in found.items() if net or tax}


def inicio_figures(month: dict) -> dict[tuple[str, str], tuple[int, int]]:
    """Inicio's figures in the shape ``registros`` gives."""

    found = {}
    for item in month["currencies"]:
        for kind, net, tax in (
            ("income", "income_before_itbis_minor", "itbis_charged_minor"),
            ("expense", "expense_before_itbis_minor", "itbis_paid_minor"),
        ):
            if item[net] or item[tax]:
                found[item["currency"], kind] = (item[net], item[tax])
    return found
