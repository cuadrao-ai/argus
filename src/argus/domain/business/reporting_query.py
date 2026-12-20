"""The fixed Registros query contract and reduction over one authorized snapshot."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Iterable, Set
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import Field

from argus.domain.business.contracts.dgii import money_text
from argus.domain.business.contracts.dossier import DetailReadiness
from argus.domain.business.contracts.facts import InheritedValue, personal_mark_admits
from argus.domain.business.country import DEFAULT_COUNTRY
from argus.domain.business.dgii_codes import EXPENSE_TYPES
from argus.domain.business.dgii_validation import billed_is_net
from argus.domain.business.document_money import (
    KIND,
    Basis,
    DocumentMoney,
    money_totals,
)
from argus.domain.business.document_type import PURCHASE, SALE
from argus.domain.business.ledger import business_day
from argus.domain.business.reporting import (
    FiscalAmount,
    FiscalTotal,
    ReportIdentity,
    ReportRow,
    summarize,
    summarize_fiscal,
)
from argus.domain.business.reporting_columns import (
    TableColumn,
    column_label,
    offered_columns,
    offering_families,
)
from argus.domain.business.reporting_preferences import (
    Contract,
    DocumentKind,
    Family,
    FiscalData,
    Period,
    Presentation,
    ReportFilters,
    ReportRequest,
    ReportRequestV2,
    Stage,
)
from argus.domain.business.reporting_preferences import (
    ReportRecipe as ReportRecipe,
)
from argus.domain.recording.currency import (
    currency_exponent,
    format_minor_units,
    parse_minor_units,
)
from argus.domain.recording.errors import RecordingInputError

CALENDAR = "America/Santo_Domingo"


class ResolvedPeriod(Contract):
    from_date: date | None
    to_date: date | None
    calendar: Literal["America/Santo_Domingo"] = CALENDAR


class ReportAttachment(Contract):
    source_id: str
    receipt_id: str | None
    filename: str | None
    media_type: str | None
    source_available: bool | None
    download_available: bool = False


class DgiiChoice(Contract):
    """One 606 answer: its code and the name the DGII list gives it."""

    code: str
    label: str


class Purchase606(Contract):
    """The two 606 answers a purchase carries. A null answer is still missing."""

    expense_type: DgiiChoice | None
    payment_form: DgiiChoice | None


class ReportRecord(DetailReadiness):
    can_edit_note: bool = False
    can_append_supporting: bool = False
    annotation_unavailable_reason: str | None = "business_annotation_unsupported"
    attachment_sources: tuple[ReportAttachment, ...] = ()
    row_id: str
    draft_id: str | None = None
    linked_activity_ids: tuple[str, ...] = ()
    revision: int
    report_date: date | None
    date_basis: Literal["document_issue", "activity_effective"]
    family: Family | None = None
    ready: bool = False
    missing_fields: tuple[TableColumn, ...] = ()
    stage: Stage | None = None
    #: Current 606/607 verdict, independent of downloaded export history.
    fiscal_data: FiscalData | None = None
    export_missing: str | None = None
    export_missing_several: bool = False
    export_line: bool = False
    technical_state: str | None = None
    workflow_blockers: tuple[str, ...] = ()
    currency: str | None = None
    gross_amount: str | None = None
    net_amount: str | None = None
    net_amount_source: Literal["read", "calculated", "edited"] | None = None
    amounts_difference: str | None = None
    inheritance: dict[str, InheritedValue] = {}
    itbis_amount: str | None = None
    goods_amount: str | None = None
    services_amount: str | None = None
    recorded_amount: str | None = None
    recorded_currency: str | None = None
    proposed_amount: str | None = None
    money_kind: str = "unknown"
    money_effect: Literal["known", "unknown", "unsupported"] = "known"
    adjustment_effect: Literal["known", "unknown", "unsupported"] | None = None
    title: str | None = None
    counterparty: str | None = None
    #: The normalized RNC or cédula Registros groups and filters by: None for
    #: a number of neither length.
    counterparty_key: str | None = None
    #: The RNC or cédula as saved, its digits, a wrong one included: the
    #: table and the file show it, and the status column names the problem.
    counterparty_id: str | None = None
    category_key: str = "uncategorized"
    funding_key: str | None = None
    funding_label: str | None = None
    funding_kind: str | None = None
    has_document: bool = False
    attachment_count: int = Field(default=0, ge=0)
    personal: bool = False
    include_606: bool | None = None
    #: None for a record the 606 never lists: a sale, a Personal record the
    #: accountant did not admit, or a purchase the owner said has no comprobante.
    dgii_606: Purchase606 | None = None
    document_kind: DocumentKind = "unknown"
    fiscal_classification: str = "unknown"
    #: The NCF or e-CF as saved, a malformed one included.
    fiscal_number: str | None = None
    note: str | None = None
    attachment_filenames: tuple[str, ...] = ()
    document_identifiers: tuple[str, ...] = ()
    settlement_status: str | None = None
    dependency_fingerprint: str = ""


class Total(Contract):
    currency: str | None
    kind: str
    basis: Literal[
        "recorded_activity_amount",
        "proposed_activity_amount",
        "document_gross_amount",
        "document_credit_adjustment",
        "document_family_amount",
        "document_net_amount",
        "document_net_credit_adjustment",
        "document_net_family_amount",
    ]
    matching_count: int
    known_amount_minor: int
    unknown_count: int
    unsupported_count: int
    complete: bool
    amount_minor: int | None
    known_amount: str | None
    amount: str | None


class FiscalReportTotal(Contract):
    currency: str | None
    kind: str
    basis: Literal["itbis", "goods", "services"]
    applicable_count: int
    populated_count: int
    known_amount_minor: int
    unknown_count: int
    unsupported_count: int
    complete: bool
    amount_minor: int | None
    known_amount: str | None
    amount: str | None


class FilterOption(Contract):
    key: str
    labels: tuple[str, ...]


class ReportOverview(Contract):
    """Readiness and fiscal counts use all table filters before pagination.
    Other counts cover the period's recorded rows."""

    needs_review: int = 0
    ready_for_export: int = 0
    needs_fiscal_data: int = 0
    not_ready: int = 0
    export_lines: int = 0


class ExcludedPersonal(Contract):
    """Matching rows the Personal mark keeps out of every total, counted by
    the family the cards group on (a sale is income, a purchase expense)."""

    income: int = 0
    expense: int = 0


class ReportColumn(Contract):
    """One column the table offers. The person can hide or move any of them."""

    key: TableColumn
    #: Locale path of its name; the web reads the words in the reader's language.
    label_key: str
    shown: bool
    #: The record families whose table offers it. A layout must leave every
    #: family's table one shown column, so the web reads this before it hides one.
    families: tuple[Family, ...]


def report_columns(
    presentation: Presentation, families: tuple[Family, ...], country: str
) -> tuple[ReportColumn, ...]:
    """The columns these families offer in this country, in the layout's order."""

    offered = offered_columns(families, country)
    return tuple(
        ReportColumn(
            key=key,
            label_key=column_label(key, families),
            shown=key not in presentation.hidden,
            families=offering_families(key),
        )
        for key in presentation.order
        if key in offered
    )


def dgii_export_form(families: tuple[Family, ...]) -> Literal["606", "607"] | None:
    return next(
        (
            direction.form
            for direction in (PURCHASE, SALE)
            if families == (direction.family,)
        ),
        None,
    )


class ReportAnswer(Contract):
    #: The request's layout after the upgrade; the web keeps this one.
    presentation: Presentation
    #: The layout of the default table, which no saved view may equal.
    default_presentation: Presentation = Field(default_factory=Presentation)
    columns: tuple[ReportColumn, ...]
    items: tuple[ReportRecord, ...]
    overview: ReportOverview = ReportOverview()
    dgii_export_form: Literal["606"] | None
    dgii_file_form: Literal["607"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    effective_sort: str = "date_desc"
    sort_unavailable_reason: str | None = None
    matching_count: int
    page: int
    page_size: int
    page_count: int
    totals: tuple[Total, ...]
    fiscal_totals: tuple[FiscalReportTotal, ...] = ()
    fingerprint: str
    captured_at: datetime
    resolved_period: ResolvedPeriod
    excluded_unknown_dates: int
    excluded_personal: ExcludedPersonal = ExcludedPersonal()
    counterparties: tuple[FilterOption, ...]
    categories: tuple[str, ...]
    #: Complete DGII 606 catalogue in code order, including for an empty Business.
    expense_types: tuple[DgiiChoice, ...]
    coverage_notes: tuple[str, ...] = (
        "records_only_evidence_separate",
        "legal_cancellation_coverage_unavailable",
        "source_document_subtype_may_be_unknown",
        "counterparty_identity_requires_explicit_tax_id",
    )


def _whole_month(day: date) -> tuple[date, date]:
    start = day.replace(day=1)
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, next_month - timedelta(days=1)


def resolve_period(
    period: Period,
    records: tuple[ReportRecord, ...] | list[ReportRecord],
    observed_at: datetime,
) -> ResolvedPeriod:
    today = business_day(observed_at)
    start, end = period.from_date, period.to_date
    if period.kind == "this_month":
        start, end = _whole_month(today)
    elif period.kind == "last_month":
        start, end = _whole_month(today.replace(day=1) - timedelta(days=1))
    elif period.kind == "latest_month":
        passed = (
            row.report_date
            for row in records
            if row.report_date is not None and row.report_date <= today
        )
        start, end = _whole_month(max(passed, default=today))
    elif period.kind == "this_year":
        start, end = date(today.year, 1, 1), date(today.year, 12, 31)
    return ResolvedPeriod(from_date=start, to_date=end)


def _text(value: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFKD", value).casefold()
        if not unicodedata.combining(char)
    ).strip()


def _expense_type_key(row: ReportRecord) -> str | None:
    if row.dgii_606 is None:
        return None
    return row.dgii_606.expense_type.code if row.dgii_606.expense_type else "missing"


def _matches_period(row: ReportRecord, period: ResolvedPeriod) -> bool:
    return period.from_date is None or (
        row.report_date is not None
        and period.from_date <= row.report_date <= period.to_date
    )


def _matches(row: ReportRecord, filters: ReportFilters, period: ResolvedPeriod) -> bool:
    if filters.ready is not None and row.ready != filters.ready:
        return False
    if filters.fiscal_data is not None and row.fiscal_data != filters.fiscal_data:
        return False
    if not _matches_period(row, period):
        return False
    for values, value in (
        (filters.record_families, row.family),
        (filters.review_stages, row.stage),
        (filters.currencies, row.currency),
        (filters.counterparties, row.counterparty_key),
        (filters.categories, row.category_key),
        (filters.expense_types, _expense_type_key(row)),
    ):
        if values and value not in values:
            return False
    if filters.has_document is not None and row.has_document != filters.has_document:
        return False
    for bound, lower in ((filters.amount_min, True), (filters.amount_max, False)):
        if bound is not None:
            if row.gross_amount is None or row.currency is None:
                return False
            amount, limit = (
                parse_minor_units(row.gross_amount, row.currency),
                parse_minor_units(bound, row.currency),
            )
            if (lower and amount < limit) or (not lower and amount > limit):
                return False
    return True


def _admitted(row: ReportRecord) -> bool:
    return personal_mark_admits(row.personal, row.include_606, sale=row.family == "sale")


def _totals(
    rows: tuple[ReportRecord, ...], identity: ReportIdentity, observed_at: datetime
) -> tuple[Total, ...]:
    rows = tuple(filter(_admitted, rows))
    result = []
    for basis, field in (
        ("recorded_activity_amount", "recorded_amount"),
        ("proposed_activity_amount", "proposed_amount"),
        ("document_gross_amount", "gross_amount"),
        ("document_credit_adjustment", "gross_amount"),
    ):
        components = []
        for row in rows:
            if (
                basis == "recorded_activity_amount"
                and not row.linked_activity_ids
                or basis == "proposed_activity_amount"
                and row.linked_activity_ids
                or basis == "document_gross_amount"
                and row.document_kind == "credit_note"
                or basis == "document_credit_adjustment"
                and row.document_kind != "credit_note"
            ):
                continue
            amount = getattr(row, field)
            currency = (
                (row.recorded_currency or row.currency)
                if basis == "recorded_activity_amount"
                else row.currency
            )
            effect = (
                row.adjustment_effect or "unknown"
                if basis == "document_credit_adjustment"
                else row.money_effect
            )
            kind = (
                row.money_kind
                if basis in ("recorded_activity_amount", "proposed_activity_amount")
                else {"sale": "income", "purchase": "expense"}.get(row.family, "unknown")
            )
            if amount is None or currency is None or kind == "unknown":
                effect = "unknown"
            components.append(
                ReportRow(
                    row.row_id,
                    row.revision,
                    row.report_date or date.min,
                    kind,
                    currency or "unknown",
                    parse_minor_units(amount, currency)
                    if amount is not None and currency is not None
                    else None,
                    effect,
                )
            )
        reduced = summarize(
            identity, components, page_number=1, page_size=25, observed_at=observed_at
        )
        for total in reduced.totals:
            fields = asdict(total) | {
                "currency": None if total.currency == "unknown" else total.currency,
                "basis": basis,
                "complete": total.complete,
                "amount_minor": total.amount_minor,
            }
            if basis == "document_credit_adjustment":
                fields["known_amount_minor"] = -total.known_amount_minor
                fields["amount_minor"] = (
                    -total.amount_minor if total.amount_minor is not None else None
                )
            fields["known_amount"] = (
                format_minor_units(fields["known_amount_minor"], total.currency)
                if fields["currency"]
                else None
            )
            fields["amount"] = (
                format_minor_units(fields["amount_minor"], total.currency)
                if fields["currency"] and fields["amount_minor"] is not None
                else None
            )
            result.append(Total(**fields))
    result.extend(_net_totals(rows))
    result.extend(_document_totals(result, rows))
    return tuple(result)


def _row_money(row: ReportRecord, basis: Basis) -> DocumentMoney:
    """Convert only the amounts this total uses, so the ITBIS and net cards
    do not round each other's amounts."""

    credit = row.document_kind == "credit_note"
    amounts: dict[str, int] = {}
    uncounted: dict[str, str] = {}
    fields = (
        (("itbis", row.itbis_amount),)
        if basis == "itbis"
        else (("total", row.gross_amount), ("net", row.net_amount))
    )
    for name, text in fields:
        if text is None:
            continue
        if row.currency is None:
            uncounted[name] = "unknown"
            continue
        try:
            amounts[name] = _fiscal_minor_units(text, row.currency)
        except RecordingInputError:
            uncounted[name] = "unsupported"
    return DocumentMoney(
        family=row.family,
        currency=row.currency,
        number=row.fiscal_number,
        sin_comprobante=row.fiscal_classification == "no_comprobante",
        credit=credit,
        total_minor=amounts.get("total"),
        net_minor=amounts.get("net"),
        itbis_minor=amounts.get("itbis"),
        effect=(row.adjustment_effect or "unknown") if credit else row.money_effect,
        uncounted=uncounted,
    )


def period_money(
    rows: Iterable[ReportRecord], basis: Basis
) -> dict[tuple[str | None, str], FiscalTotal]:
    """One basis's money of a period's rows, by currency and family kind: the
    totals Registros' cards and Inicio's month show. The Personal mark alone
    decides whether a row counts, and then every basis counts it."""

    return money_totals((_row_money(row, basis) for row in rows if _admitted(row)), basis)


def _amount_text(minor: int | None, currency: str | None) -> str | None:
    return format_minor_units(minor, currency) if currency and minor is not None else None


def _net_totals(rows: tuple[ReportRecord, ...]) -> list[Total]:
    result = []
    for credit in (False, True):
        part = [row for row in rows if (row.document_kind == "credit_note") == credit]
        for total in period_money(part, "net_amount").values():
            result.append(
                Total(
                    currency=total.currency,
                    kind=total.kind,
                    basis="document_net_credit_adjustment"
                    if credit
                    else "document_net_amount",
                    matching_count=total.applicable_count,
                    known_amount_minor=total.known_amount_minor,
                    unknown_count=total.unknown_count,
                    unsupported_count=total.unsupported_count,
                    complete=total.complete,
                    amount_minor=total.amount_minor,
                    known_amount=_amount_text(total.known_amount_minor, total.currency),
                    amount=_amount_text(total.amount_minor, total.currency),
                )
            )
    return result


def _fiscal_minor_units(amount: str, currency: str) -> int:
    """Count subcent reads at cents. Other scales still require exact minor units."""

    try:
        return parse_minor_units(amount, currency)
    except RecordingInputError as error:
        if error.code != "amount_precision":
            raise
    if currency_exponent(currency) == 2:
        amount = money_text(Decimal(amount))
    else:
        amount = amount.strip().rstrip("0").rstrip(".")
    return parse_minor_units(amount, currency)


def _fiscal_totals(rows: tuple[ReportRecord, ...]) -> tuple[FiscalReportTotal, ...]:
    """ITBIS from ``document_money``: a sale's charged ITBIS, a purchase's
    creditable ITBIS. Servicios and Bienes come from the 606 declaration."""

    admitted = tuple(filter(_admitted, rows))
    totals = list(period_money(admitted, "itbis").values())
    components = []
    for row in admitted:
        if row.dgii_606 is None:
            continue
        credit = row.document_kind == "credit_note"
        sides = (row.services_amount, row.goods_amount)
        adds_up = sides != (None, None) and billed_is_net(*sides, row.net_amount)
        for basis, amount in (
            ("goods", row.goods_amount),
            ("services", row.services_amount),
        ):
            populated = amount is not None
            if adds_up:
                # A purchase whose two sides are its net has a blank side of zero.
                amount = amount or "0"
            effect = (row.adjustment_effect or "unknown") if credit else row.money_effect
            if amount is None or row.currency is None or row.family is None:
                effect = "unknown"
            amount_minor = None
            if amount is not None and row.currency is not None:
                try:
                    amount_minor = _fiscal_minor_units(amount, row.currency)
                except RecordingInputError:
                    effect = "unsupported"
            components.append(
                FiscalAmount(
                    currency=row.currency,
                    kind=KIND[row.family],
                    basis=basis,
                    amount_minor=amount_minor,
                    populated=populated,
                    effect=effect,
                    sign=-1 if credit else 1,
                    adds_up=adds_up,
                )
            )
    totals.extend(summarize_fiscal(components))
    return tuple(
        FiscalReportTotal(
            **asdict(total),
            complete=total.complete,
            amount_minor=total.amount_minor,
            known_amount=_amount_text(total.known_amount_minor, total.currency),
            amount=_amount_text(total.amount_minor, total.currency),
        )
        for total in sorted(
            totals, key=lambda total: (total.currency or "", total.kind, total.basis)
        )
    )


def _document_totals(
    components: list[Total], rows: tuple[ReportRecord, ...]
) -> list[Total]:
    groups: dict[tuple[str | None, str, str], list[Total]] = {}
    for component in components:
        if component.basis in (
            "document_gross_amount",
            "document_credit_adjustment",
            "document_net_amount",
            "document_net_credit_adjustment",
        ):
            basis = (
                "document_net_family_amount"
                if "net" in component.basis
                else "document_family_amount"
            )
            groups.setdefault((component.currency, component.kind, basis), []).append(
                component
            )
    totals = []
    for (currency, kind, basis), members in groups.items():
        known = sum(member.known_amount_minor for member in members)
        unknown = sum(member.unknown_count for member in members)
        unsupported = sum(member.unsupported_count for member in members)
        complete = unknown == unsupported == 0
        totals.append(
            Total(
                currency=currency,
                kind=kind,
                basis=basis,
                matching_count=sum(member.matching_count for member in members),
                known_amount_minor=known,
                unknown_count=unknown,
                unsupported_count=unsupported,
                complete=complete,
                amount_minor=known if complete else None,
                known_amount=format_minor_units(known, currency) if currency else None,
                amount=format_minor_units(known, currency)
                if currency and complete
                else None,
            )
        )
    return totals


def count_not_ready(records: tuple[ReportRecord, ...] | list[ReportRecord]) -> int:
    return sum(not row.ready for row in records)


def _indexed(row: ReportRecord, query: str, ids: Set[str]) -> bool:
    return not query.strip() or any(id_ in ids for id_ in row.linked_activity_ids)


def matching_records(
    records: tuple[ReportRecord, ...] | list[ReportRecord],
    request: ReportRequest | ReportRequestV2,
    observed_at: datetime,
    *,
    matching_ids: Set[str],
) -> tuple[ReportRecord, ...]:
    period = resolve_period(request.filters.period, records, observed_at)
    rows = [
        row
        for row in records
        if _indexed(row, request.filters.q, matching_ids)
        and _matches(row, request.filters, period)
    ]
    sort, _ = effective_sort(rows, request.sort)
    field, direction = sort.split("_")

    def value(row: ReportRecord) -> object:
        if field == "name":
            return _text(row.title) if row.title else None
        if field == "amount":
            return (
                parse_minor_units(row.gross_amount, row.currency)
                if row.gross_amount is not None and row.currency
                else None
            )
        return row.report_date

    known = [row for row in rows if value(row) is not None]
    missing = [row for row in rows if value(row) is None]
    known.sort(key=lambda row: row.row_id)
    known.sort(key=value, reverse=direction == "desc")
    return tuple(known + sorted(missing, key=lambda row: row.row_id))


def effective_sort(
    rows: list[ReportRecord] | tuple[ReportRecord, ...], requested: str
) -> tuple[str, str | None]:
    currencies = {row.currency for row in rows}
    if requested.startswith("amount_") and (len(currencies) != 1 or None in currencies):
        return "date_desc", "amount_sort_requires_single_known_currency"
    return requested, None


def run_query(
    identity: ReportIdentity,
    records: tuple[ReportRecord, ...] | list[ReportRecord],
    request: ReportRequest | ReportRequestV2,
    observed_at: datetime,
    *,
    country: str = DEFAULT_COUNTRY,
    matching_ids: Set[str],
) -> ReportAnswer:
    ids = [row.row_id for row in records]
    effects = [effect for row in records for effect in row.linked_activity_ids]
    if len(ids) != len(set(ids)) or len(effects) != len(set(effects)):
        raise ValueError("duplicate canonical report record or activity")
    period = resolve_period(request.filters.period, records, observed_at)
    rows = matching_records(records, request, observed_at, matching_ids=matching_ids)
    semantic = request.model_dump(
        mode="json", exclude={"page", "page_size", "presentation"}
    )
    # Multiselect order and repeated keys do not change the semantic query.
    for key, value in semantic["filters"].items():
        if isinstance(value, list):
            semantic["filters"][key] = sorted(set(value))
    semantic["filters"]["q"] = _text(request.filters.q)
    excluded_unknown_dates = (
        sum(
            row.report_date is None
            and _indexed(row, request.filters.q, matching_ids)
            and _matches(
                row, request.filters, ResolvedPeriod(from_date=None, to_date=None)
            )
            for row in records
        )
        if period.from_date is not None
        else 0
    )
    expense_types = tuple(
        DgiiChoice(code=code, label=label) for code, label in sorted(EXPENSE_TYPES.items())
    )
    family_records = [
        row
        for row in records
        if not request.filters.record_families
        or row.family in request.filters.record_families
    ]
    parties: dict[str, str] = {}
    for row in sorted(
        family_records,
        key=lambda row: (
            -(row.report_date.toordinal() if row.report_date else 0),
            row.row_id,
        ),
    ):
        if row.counterparty_key and row.counterparty:
            parties.setdefault(row.counterparty_key, row.counterparty)
    for row in family_records:
        if row.counterparty_key:
            parties.setdefault(row.counterparty_key, row.counterparty_key)
    options = {
        "counterparties": sorted(parties.items()),
        "categories": sorted({row.category_key for row in records}),
        "expense_types": [choice.model_dump(mode="json") for choice in expense_types],
    }
    payload = {
        "excluded_unknown_dates": excluded_unknown_dates,
        "options": options,
        "contract": "registros_v1",
        "scope": asdict(replace(identity, query_fingerprint="")),
        "query": semantic,
        "resolved_period": period.model_dump(mode="json"),
        "rows": [row.model_dump(mode="json") for row in rows],
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    offset = (request.page - 1) * request.page_size
    overview_rows = [row for row in records if _matches_period(row, period)]
    overview = ReportOverview(
        not_ready=count_not_ready(rows),
        needs_fiscal_data=sum(row.fiscal_data == "missing" for row in rows),
        needs_review=sum(row.stage == "needs_review" for row in overview_rows),
        ready_for_export=sum(row.stage == "ready_for_export" for row in overview_rows),
        export_lines=sum(row.export_line for row in overview_rows),
    )
    chosen_sort, reason = effective_sort(rows, request.sort)
    left_out = [row for row in rows if not _admitted(row)]
    presentation = (
        request.presentation if isinstance(request, ReportRequestV2) else Presentation()
    )
    form = dgii_export_form(request.filters.record_families)
    return ReportAnswer(
        dgii_export_form=form if form == PURCHASE.form else None,
        dgii_file_form=form if form == SALE.form else None,
        presentation=presentation,
        columns=report_columns(presentation, request.filters.record_families, country),
        excluded_personal=ExcludedPersonal(
            income=sum(row.family == "sale" for row in left_out),
            expense=sum(row.family == "purchase" for row in left_out),
        ),
        overview=overview,
        effective_sort=chosen_sort,
        sort_unavailable_reason=reason,
        items=rows[offset : offset + request.page_size],
        matching_count=len(rows),
        page=request.page,
        page_size=request.page_size,
        page_count=(len(rows) + request.page_size - 1) // request.page_size,
        totals=_totals(rows, identity, observed_at),
        fiscal_totals=_fiscal_totals(rows),
        fingerprint=fingerprint,
        captured_at=observed_at,
        resolved_period=period,
        excluded_unknown_dates=excluded_unknown_dates,
        counterparties=tuple(
            FilterOption(key=key, labels=(label,))
            for key, label in sorted(parties.items())
        ),
        categories=tuple(sorted({row.category_key for row in records})),
        expense_types=expense_types,
    )
