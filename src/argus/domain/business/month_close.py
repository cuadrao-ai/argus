"""Month close over the accepted documents Registros lists.

The month reads the Registros rows of the Business, so its figures are the
totals the Registros cards show for the same documents. Open items, the
settlement and bank matching still project each recorded activity with its
draft (``project_documents``).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal

from loguru import logger
from pydantic import ValidationError

from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.dgii import PurchaseDeclaration
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    Known,
    fiscal_inclusion,
    is_personal,
    is_sin_comprobante,
    personal_mark_admits,
)
from argus.domain.business.dgii_validation import credit_note
from argus.domain.business.document_money import (
    DocumentMoney,
    Family,
    purchase_cost,
    signed_before_itbis,
)
from argus.domain.business.document_type import (
    SALE,
    DocumentType,
    direction,
    money_document_type,
)
from argus.domain.business.fiscal_identity import normalized_ncf
from argus.domain.business.ledger import occurred_on
from argus.domain.business.purchase_review import net_after_discount, net_amount
from argus.domain.business.reporting import FiscalTotal
from argus.domain.business.reporting_query import ReportRecord, period_money
from argus.domain.recording.currency import (
    currency_exponent,
    format_minor_units,
    parse_minor_units,
)
from argus.domain.recording.errors import RecordingInputError

if TYPE_CHECKING:
    from argus.domain.business.reporting_store import RecordedRecord

DocumentKind = Literal["invoice", "receipt"]
PAYMENT_METHODS = ("efectivo", "transferencia", "tarjeta", "credito", "otro")
FAMILY: dict[DocumentKind, Family] = {"receipt": "purchase", "invoice": "sale"}
ROLE: dict[Family, DocumentKind] = {family: role for role, family in FAMILY.items()}
_STATUS = {
    "invoice": frozenset({"pendiente", "cobrado"}),
    "receipt": frozenset({"pendiente", "pagado"}),
}


@dataclass(frozen=True)
class MonthDocument:
    activity_id: str
    space_id: str
    role: DocumentKind
    currency: str
    total_minor: int
    itbis_minor: int | None
    occurred_on: date
    rnc: str | None
    ncf: str | None
    ecf: str | None
    personal: bool
    include_606: bool | None
    status: str
    settled_on: date | None
    payment_method: str | None
    counterparty: str | None = None
    sin_comprobante: bool = False
    due_on: date | None = None
    #: A receipt's 606 Forma de Pago code, from its declaration; the one
    #: value the review, the approval and the export read.
    payment_form: str | None = None
    net_amount_minor: int | None = None
    #: Whether the record has a document, so the month's amounts before ITBIS
    #: count it (``ReportRecord.date_basis``).
    documented: bool = True


@dataclass(frozen=True)
class Settlement:
    status: str
    settled_on: date | None
    payment_method: str | None


IMPLICIT = Settlement("pendiente", None, None)
#: The activity kinds a document settles: cobrado, pagado or pendiente.
SETTLED_KINDS = frozenset({"income", "expense"})
Write = Callable[[Settlement, Settlement], None]


def month_period(month: str) -> tuple[date, date]:
    if len(month) != 7 or month[4] != "-":
        raise ValueError("month_invalid")
    year_text, month_text = month[:4], month[5:]
    if not (year_text.isdigit() and month_text.isdigit()):
        raise ValueError("month_invalid")
    year, number = int(year_text), int(month_text)
    if not 1 <= number <= 12:
        raise ValueError("month_invalid")
    start = date(year, number, 1)
    end = (
        date(year + 1, 1, 1) - timedelta(days=1)
        if number == 12
        else date(year, number + 1, 1) - timedelta(days=1)
    )
    return start, end


def to_minor(text: str, currency: str) -> int:
    """Round half up to the currency's digits, then take the integer minor units.

    The source string is not written back. Extra digits exist only inside this
    conversion.
    """

    exponent = currency_exponent(currency)
    quantum = Decimal(1).scaleb(-exponent)
    rounded = Decimal(text).quantize(quantum, rounding=ROUND_HALF_UP)
    return parse_minor_units(format(rounded, "f"), currency)


def before_itbis(total_minor: int, itbis_minor: int | None) -> int:
    result = net_amount(total=str(total_minor), itbis=str(itbis_minor or 0))
    return int(Decimal(result.amount)) if result.amount is not None else 0


def document_net(document: MonthDocument) -> int:
    if document.net_amount_minor is not None:
        return document.net_amount_minor
    return before_itbis(document.total_minor, document.itbis_minor)


def money_of(document: MonthDocument) -> DocumentMoney:
    """The line's money as ``document_money`` counts one document."""

    number = document.ecf or document.ncf
    return DocumentMoney(
        family=FAMILY[document.role],
        currency=document.currency,
        number=number,
        sin_comprobante=document.sin_comprobante,
        credit=credit_note(number),
        total_minor=document.total_minor,
        net_minor=document_net(document),
        itbis_minor=document.itbis_minor,
    )


def net_result(income_before: int, expense_before: int) -> int:
    return income_before - expense_before


def _fiscal(document: MonthDocument) -> bool:
    return bool(document.ncf or document.ecf)


def in_month(document: MonthDocument, start: date, end: date) -> bool:
    return start <= document.occurred_on <= end


def in_close(document: MonthDocument) -> bool:
    return personal_mark_admits(
        document.personal, document.include_606, sale=document.role == "invoice"
    )


@dataclass(frozen=True)
class MonthMoney:
    """One currency's figures for the month."""

    income_before_itbis: int = 0
    expense_before_itbis: int = 0
    itbis_charged: int = 0
    itbis_paid: int = 0
    itbis_collected: int = 0


def month_money(rows: Iterable[ReportRecord]) -> dict[str, MonthMoney]:
    """The figures of the month's Registros rows by currency, from
    ``period_money``: the known part of each total the Registros cards show for
    the same rows. ITBIS collected is the charged part of the sales marked
    cobrado."""

    rows = tuple(rows)
    before = period_money(rows, "net_amount")
    tax = period_money(rows, "itbis")
    collected = period_money(
        (row for row in rows if row.settlement_status == "cobrado"), "itbis"
    )

    def known(totals: Mapping[tuple, FiscalTotal], currency: str, kind: str) -> int:
        found = totals.get((currency, kind))
        return found.known_amount_minor if found else 0

    result = {}
    for currency in sorted({key[0] for key in (*before, *tax) if key[0] is not None}):
        part = MonthMoney(
            known(before, currency, "income"),
            known(before, currency, "expense"),
            known(tax, currency, "income"),
            known(tax, currency, "expense"),
            known(collected, currency, "income"),
        )
        if part != MonthMoney():
            result[currency] = part
    return result


def month_document(
    row: ReportRecord, recorded: RecordedRecord, space_id: str
) -> MonthDocument | None:
    """A Registros row as a month-close line: the row's date, family, marks
    and amounts, and the approved record's RNC, numbers, due date and 606
    Forma de Pago. None for a record no settlement holds, such as a purchase
    refund, and for a row with no family, currency, date or total. The month's
    money counts every row (``month_money``); its lines are the settled ones."""

    currency = row.currency
    role = ROLE.get(row.family) if row.family else None
    total = minor_or_none(row.gross_amount, currency) if currency else None
    if (
        recorded.row.kind not in SETTLED_KINDS
        or role is None
        or currency is None
        or row.report_date is None
        or total is None
    ):
        return None
    approved = recorded.approved
    settled = recorded.settlement or IMPLICIT
    declaration = approved.declaration
    return MonthDocument(
        activity_id=row.linked_activity_ids[0],
        space_id=space_id,
        role=role,
        currency=currency,
        total_minor=total,
        itbis_minor=minor_or_none(row.itbis_amount, currency),
        occurred_on=row.report_date,
        rnc=_fiscal_text(approved.facts, "rnc"),
        ncf=_fiscal_text(approved.facts, "ncf"),
        ecf=_fiscal_text(approved.facts, "ecf"),
        personal=row.personal,
        include_606=row.include_606,
        status=settled.status,
        settled_on=settled.settled_on,
        payment_method=settled.payment_method,
        counterparty=row.counterparty,
        sin_comprobante=row.fiscal_classification == "no_comprobante",
        due_on=approved.due_on,
        payment_form=declaration.payment_method
        if isinstance(declaration, PurchaseDeclaration)
        else None,
        net_amount_minor=minor_or_none(row.net_amount, currency),
        documented=row.date_basis == "document_issue",
    )


def plan_settlement(
    kind: DocumentKind, current: Settlement, command: Settlement
) -> Settlement | None:
    allowed = _STATUS[kind]
    if command.status not in allowed:
        raise ActionError("invalid_input", "business_status_invalid")
    if (
        command.payment_method is not None
        and command.payment_method not in PAYMENT_METHODS
    ):
        raise ActionError("invalid_input", "business_payment_method_invalid")
    pending = command.status == "pendiente"
    if pending and (command.settled_on is not None or command.payment_method is not None):
        raise ActionError("invalid_input", "business_settlement_incomplete")
    if not pending and (command.settled_on is None or command.payment_method is None):
        raise ActionError("invalid_input", "business_settlement_incomplete")
    if command == current:
        return None
    return command


def set_document_status(
    auth,
    documents: Sequence[MonthDocument],
    space_id: str,
    activity_id: str,
    command: Settlement,
    current: Settlement,
    write: Write,
) -> tuple[DocumentKind, Settlement, bool]:
    auth.require("prepare")
    match = next(
        (
            document
            for document in documents
            if document.activity_id == activity_id and document.space_id == space_id
        ),
        None,
    )
    if match is None:
        raise ActionError("not_found", "business_record_not_found")
    planned = plan_settlement(match.role, current, command)
    if planned is None:
        return match.role, current, False
    write(current, planned)
    return match.role, planned, True


def _line(document: MonthDocument, settlement: bool = True) -> dict:
    """One document as the month close lists it; its cobrado or pagado status
    only while settlement is on."""

    currency = document.currency
    before = (
        purchase_cost(money_of(document))
        if document.role == "receipt"
        else document_net(document)
    )
    itbis = document.itbis_minor
    line = {
        "activity_id": document.activity_id,
        "document_kind": document.role,
        "currency": currency,
        "occurred_on": document.occurred_on.isoformat(),
        "total_minor": document.total_minor,
        "total": format_minor_units(document.total_minor, currency),
        "before_itbis_minor": before,
        "before_itbis": format_minor_units(before, currency),
        "itbis_minor": itbis,
        "itbis": None if itbis is None else format_minor_units(itbis, currency),
        "counterparty": document.counterparty,
        "rnc": document.rnc,
        "ncf": document.ncf,
        "ecf": document.ecf,
        "status": document.status,
        "sin_comprobante": document.sin_comprobante,
        "due_on": None if document.due_on is None else document.due_on.isoformat(),
        "payment_form": document.payment_form,
    }
    if not settlement:
        del line["status"]
    return line


#: A currency block's figures that only cobrado, pagado or pendiente give.
BLOCK_SETTLEMENT_FIELDS = frozenset(
    {
        "cuentas_por_cobrar_minor",
        "cuentas_por_cobrar",
        "cuentas_por_pagar_minor",
        "cuentas_por_pagar",
        "itbis_cobrado_minor",
        "itbis_cobrado",
        "by_status",
    }
)


def _pair(minor: int, currency: str) -> dict[str, int | str]:
    return {"minor": minor, "amount": format_minor_units(minor, currency)}


def summarize(
    documents: Sequence[MonthDocument],
    start: date,
    end: date,
    no_payment_form: Collection[str] = (),
    missing: Mapping[str, Sequence[str]] | None = None,
    settlement: bool = True,
    bandeja: Mapping[str, int] | None = None,
    *,
    money: Mapping[str, MonthMoney],
) -> dict:
    """The month's money and lists. ``documents`` and ``money`` come from the
    same Registros rows (``month_document``, ``month_money``).
    ``no_payment_form`` names the activities the 606 holds for a missing Forma
    de Pago, and ``missing`` what the 606 or 607 still needs from each activity
    it holds, in the export's own words; the export owns both rules.
    ``bandeja`` is how many of the month's documents the Bandeja still holds,
    by currency. Each currency block counts the month's documents: how many
    the figures count, how many there are in all (the Bandeja's included) and
    how many wait in the Bandeja. ``closed`` is month completion alone. Without
    ``settlement`` nothing here says cobrado, pagado or pendiente: no
    receivables or payables, no status on a line, no counts by status and no
    ITBIS cobrado, and the net result (income minus expenses of the approved
    records) is final: it is shown in its own currency, so no rate holds it."""

    def line(document: MonthDocument) -> dict:
        return _line(document, settlement)

    chosen = [
        document
        for document in documents
        if in_month(document, start, end) and in_close(document)
    ]
    reasons = []
    missing_rnc = []
    missing_ncf = []
    ncf_malformed = []
    missing_payment_form = []
    missing_fiscal_data = []
    for document in sorted(chosen, key=lambda item: (item.occurred_on, item.activity_id)):
        if missing and document.activity_id in missing:
            missing_fiscal_data.append(
                {**line(document), "missing": list(missing[document.activity_id])}
            )
        if document.sin_comprobante:
            continue
        if (
            document.activity_id in no_payment_form
            and document.role == "receipt"
            and document.payment_form is None
        ):
            missing_payment_form.append(line(document))
        if not document.rnc:
            reasons.append(
                {
                    "code": "missing_rnc",
                    "activity_id": document.activity_id,
                    "document_kind": document.role,
                }
            )
            missing_rnc.append(line(document))
        if not _fiscal(document) or normalized_ncf(document.ecf or document.ncf) is None:
            reasons.append(
                {
                    "code": "missing_ncf",
                    "activity_id": document.activity_id,
                    "document_kind": document.role,
                }
            )
            missing_ncf.append(line(document))
            if _fiscal(document):
                ncf_malformed.append(line(document))
    receivables = [
        _line(document)
        for document in chosen
        if document.role == "invoice" and document.status == "pendiente"
    ]
    payables = [
        _line(document)
        for document in chosen
        if document.role == "receipt" and document.status == "pendiente"
    ]
    waiting = {currency: count for currency, count in (bandeja or {}).items() if count}
    currencies = sorted(
        {document.currency for document in chosen} | set(money) | set(waiting)
    )
    blocks = []
    for currency in currencies:
        part = money.get(currency, MonthMoney())
        status = {
            "invoices": {
                "pendiente": {"count": 0, "before_itbis_minor": 0},
                "cobrado": {"count": 0, "before_itbis_minor": 0},
            },
            "receipts": {
                "pendiente": {"count": 0, "before_itbis_minor": 0},
                "pagado": {"count": 0, "before_itbis_minor": 0},
            },
        }
        for document in chosen:
            if document.currency != currency:
                continue
            group = "invoices" if document.role == "invoice" else "receipts"
            cell = status[group][document.status]
            cell["count"] += 1
            cell["before_itbis_minor"] += signed_before_itbis(money_of(document))
        mine = [document for document in chosen if document.currency == currency]
        income = part.income_before_itbis
        expense = part.expense_before_itbis
        charged = part.itbis_charged
        paid = part.itbis_paid
        pending_count = (
            status["invoices"]["pendiente"]["count"]
            + status["receipts"]["pendiente"]["count"]
        )
        receivable = sum(
            item["total_minor"] for item in receivables if item["currency"] == currency
        )
        payable = sum(
            item["total_minor"] for item in payables if item["currency"] == currency
        )
        shown = {
            "income_before_itbis": _pair(income, currency),
            "expense_before_itbis": _pair(expense, currency),
            "net_result": _pair(net_result(income, expense), currency),
            "itbis_charged": _pair(charged, currency),
            "itbis_paid": _pair(paid, currency),
            "itbis_cobrado": _pair(part.itbis_collected, currency),
            "cuentas_por_cobrar": _pair(receivable, currency),
            "cuentas_por_pagar": _pair(payable, currency),
        }
        block = {
            "currency": currency,
            "income_before_itbis_minor": shown["income_before_itbis"]["minor"],
            "income_before_itbis": shown["income_before_itbis"]["amount"],
            "expense_before_itbis_minor": shown["expense_before_itbis"]["minor"],
            "expense_before_itbis": shown["expense_before_itbis"]["amount"],
            "net_result_minor": shown["net_result"]["minor"],
            "net_result": shown["net_result"]["amount"],
            "itbis_charged_minor": shown["itbis_charged"]["minor"],
            "itbis_charged": shown["itbis_charged"]["amount"],
            "itbis_paid_minor": shown["itbis_paid"]["minor"],
            "itbis_paid": shown["itbis_paid"]["amount"],
            "itbis_cobrado_minor": shown["itbis_cobrado"]["minor"],
            "itbis_cobrado": shown["itbis_cobrado"]["amount"],
            "cuentas_por_cobrar_minor": shown["cuentas_por_cobrar"]["minor"],
            "cuentas_por_cobrar": shown["cuentas_por_cobrar"]["amount"],
            "cuentas_por_pagar_minor": shown["cuentas_por_pagar"]["minor"],
            "cuentas_por_pagar": shown["cuentas_por_pagar"]["amount"],
            "by_status": status,
            # The net is shown in its own currency, so no rate holds it: only
            # this currency's documents still to mark, while settlement is on.
            # A rate matters only where the 606 and 607 convert to pesos.
            "net_result_final": pending_count == 0 or not settlement,
            "documents_counted": sum(document.documented for document in mine),
            "documents_total": len(mine) + waiting.get(currency, 0),
            "documents_in_bandeja": waiting.get(currency, 0),
        }
        if not settlement:
            block = {
                key: value
                for key, value in block.items()
                if key not in BLOCK_SETTLEMENT_FIELDS
            }
        blocks.append(block)
    in_scope = [document.occurred_on for document in documents if in_close(document)]
    # Whether the Business holds documents in more than one currency in any
    # month, so the currency choice stays in view in a month of one.
    held = {document.currency for document in documents if in_close(document)}
    summary = {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "closed": not reasons,
        "reasons": reasons,
        "earliest_month": min(in_scope).strftime("%Y-%m") if in_scope else None,
        "more_than_one_currency": len(held | set(waiting)) > 1,
        "currencies": blocks,
        "missing_rnc": missing_rnc,
        "ncf_malformed": ncf_malformed,
        "missing_ncf": missing_ncf,
        "missing_payment_form": missing_payment_form,
        "missing_fiscal_data": missing_fiscal_data,
        "missing_fiscal_rows": fiscal_rows(missing_fiscal_data),
    }
    if settlement:
        summary["cuentas_por_cobrar"] = receivables
        summary["cuentas_por_pagar"] = payables
    return summary


def fiscal_rows(held: Sequence[Mapping]) -> list[dict]:
    """Para cerrar's "Faltan datos fiscales" rows: one per family (Compras,
    then Ventas), each opening Registros on that tab, which shows one currency
    at a time. A family whose held documents this month are in more than one
    currency gets a row per currency, so each row opens exactly what it
    counts."""

    counts: dict[str, dict[str, int]] = {"purchase": {}, "sale": {}}
    for line in held:
        family = counts[FAMILY[line["document_kind"]]]
        family[line["currency"]] = family.get(line["currency"], 0) + 1
    return [
        {
            "family": family,
            "currency": currency,
            "count": count,
            "by_currency": len(currencies) > 1,
        }
        for family, currencies in counts.items()
        for currency, count in sorted(currencies.items())
    ]


def draft_close_day(receipt_on: object, arrived_at: object) -> date:
    """The day a draft still in the Bandeja counts toward for month close: its
    receipt date when known, otherwise the day it arrived in the recording
    time zone. Notes pass no receipt date."""

    if receipt_on not in (None, ""):
        return _as_date(receipt_on)
    from argus.domain.recording.records import DEFAULT_TIME_ZONE

    if isinstance(arrived_at, str):
        arrived_at = datetime.fromisoformat(arrived_at.replace("Z", "+00:00"))
    return occurred_on({"occurred_at": arrived_at, "time_zone": DEFAULT_TIME_ZONE})


def unreviewed_in_month(
    drafts: Iterable[tuple[date, str]], start: date, end: date
) -> dict[str, int]:
    """How many drafts the Bandeja holds in the month, by currency."""

    counts: dict[str, int] = {}
    for day, currency in drafts:
        if start <= day <= end:
            counts[currency] = counts.get(currency, 0) + 1
    return counts


def with_unreviewed(summary: dict) -> dict:
    """The month close with drafts still in the Bandeja as one blocking reason
    and one count, the sum of its currency blocks' ``documents_in_bandeja``.
    The web words the reason from the code, the count and the month."""

    count = sum(block["documents_in_bandeja"] for block in summary["currencies"])
    reasons = list(summary["reasons"])
    if count:
        reasons.append({"code": "movimientos_sin_revisar", "count": count})
    return {
        **summary,
        "closed": summary["closed"] and not count,
        "reasons": reasons,
        "unreviewed_movements_count": count,
    }


OPEN_ITEMS_CAP = 100


def overdue(document: MonthDocument, today: date) -> bool:
    """Still pending past its due date. A document with no due date is never
    overdue, and neither is one due today."""

    return (
        document.status == "pendiente"
        and document.due_on is not None
        and document.due_on < today
    )


def open_items(
    documents: Sequence[MonthDocument], today: date, cap: int = OPEN_ITEMS_CAP
) -> dict:
    """Every pending document the month close would list, from any month.

    Soonest due date first; documents with no due date follow, oldest first.
    ``count``, the per-currency totals and ``overdue`` cover every pending
    document, including the ones past ``cap``.
    """

    pending = sorted(
        (
            document
            for document in documents
            if in_close(document) and document.status == "pendiente"
        ),
        key=lambda document: (
            document.due_on is None,
            document.due_on or date.min,
            document.occurred_on,
            document.activity_id,
        ),
    )
    return {
        "today": today.isoformat(),
        "cuentas_por_cobrar": _open_list(
            [document for document in pending if document.role == "invoice"], today, cap
        ),
        "cuentas_por_pagar": _open_list(
            [document for document in pending if document.role == "receipt"], today, cap
        ),
    }


def _currency_totals(documents: Sequence[MonthDocument]) -> list[dict]:
    totals: dict[str, int] = {}
    for document in documents:
        currency = document.currency
        totals[currency] = totals.get(currency, 0) + document.total_minor
    return [
        {
            "currency": currency,
            "total_minor": minor,
            "total": format_minor_units(minor, currency),
        }
        for currency, minor in sorted(totals.items())
    ]


def _open_list(documents: Sequence[MonthDocument], today: date, cap: int) -> dict:
    late = [document for document in documents if overdue(document, today)]
    return {
        "count": len(documents),
        "totals": _currency_totals(documents),
        "overdue": {"count": len(late), "totals": _currency_totals(late)},
        "items": [_line(document) for document in documents[:cap]],
    }


def minor_or_none(text: str | None, currency: str) -> int | None:
    if text is None:
        return None
    try:
        return to_minor(text, currency)
    except (RecordingInputError, InvalidOperation):
        return None


@dataclass(frozen=True)
class FiscalParts:
    rnc: str | None
    ncf: str | None
    ecf: str | None
    itbis_minor: int | None
    personal: bool
    include_606: bool | None
    counterparty: str | None = None
    sin_comprobante: bool = False
    due_on: date | None = None
    payment_form: str | None = None
    net_amount_minor: int | None = None
    #: The draft's type, the one owner of invoice or receipt. None with no draft.
    document_type: DocumentType | None = None


_NO_FISCAL = FiscalParts(None, None, None, None, False, None)


def _known(fact: object) -> object | None:
    return fact.value if isinstance(fact, Known) else None


def _fiscal_text(facts: BusinessFacts, name: str) -> str | None:
    return _text(_known(getattr(facts.fiscal, name))) if facts.fiscal else None


def read_fiscal(
    resolution: Mapping | None, currency: str, *, total_minor: int | None = None
) -> FiscalParts:
    """RNC, fiscal number, ITBIS, marks, counterparty, and due date from one draft.

    An unreadable draft contributes no fiscal parts. The activity total is not
    read from the draft.
    """

    typed = resolution.get("business") if isinstance(resolution, Mapping) else None
    if not isinstance(typed, Mapping):
        return _NO_FISCAL
    try:
        parsed = BusinessResolution.model_validate(typed)
    except ValidationError:
        logger.info("month_close_resolution_unreadable")
        return _NO_FISCAL
    facts = parsed.facts
    return FiscalParts(
        _fiscal_text(facts, "rnc"),
        _fiscal_text(facts, "ncf"),
        _fiscal_text(facts, "ecf"),
        minor_or_none(_fiscal_text(facts, "itbis"), currency),
        is_personal(facts),
        fiscal_inclusion(facts),
        _text(_known(facts.counterparty)),
        is_sin_comprobante(facts),
        parsed.due_on,
        parsed.dgii.payment_method
        if isinstance(parsed.dgii, PurchaseDeclaration)
        else None,
        net_amount_minor=minor_or_none(
            net_after_discount(
                facts,
                parsed.dgii,
                total=format_minor_units(total_minor, currency)
                if total_minor is not None
                else None,
            ),
            currency,
        ),
        document_type=parsed.document_type,
    )


def _text(value: object) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _as_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def document_settlement(
    activity: Mapping, settlements: Mapping[str, Mapping]
) -> Settlement | None:
    """The settlement of a recorded income or expense: ``pendiente`` until a
    stored row settles it. A transfer has none."""

    if activity.get("kind") not in SETTLED_KINDS:
        return None
    row = settlements.get(str(activity["activity_id"]))
    if row is None:
        return IMPLICIT
    return Settlement(
        str(row["status"]),
        _as_date(row.get("settled_on")),
        _text(row.get("payment_method")),
    )


def project_documents(
    activities: Sequence[Mapping],
    resolutions: Sequence[Mapping],
    settlements: Mapping[str, Mapping],
    space_id: str,
) -> list[MonthDocument]:
    """One document per recorded income or expense. Transfers stay out.

    ``resolutions`` is newest first. The first draft for an activity wins.
    Status comes only from ``settlements``.
    """

    latest: dict[str, Mapping] = {}
    for row in resolutions:
        latest.setdefault(str(row["activity_id"]), row)
    documents = []
    for activity in activities:
        settlement = document_settlement(activity, settlements)
        if settlement is None:
            continue
        activity_id = str(activity["activity_id"])
        parts = read_fiscal(
            latest.get(activity_id, {}).get("resolution"),
            activity["currency"],
            total_minor=int(activity["amount_minor"]),
        )
        document_type = parts.document_type or money_document_type(activity["kind"])
        documents.append(
            MonthDocument(
                activity_id=activity_id,
                space_id=space_id,
                role="invoice" if direction(document_type) is SALE else "receipt",
                currency=str(activity["currency"]),
                total_minor=int(activity["amount_minor"]),
                itbis_minor=parts.itbis_minor,
                occurred_on=occurred_on(activity),
                rnc=parts.rnc,
                ncf=parts.ncf,
                ecf=parts.ecf,
                personal=parts.personal,
                include_606=parts.include_606,
                counterparty=parts.counterparty,
                sin_comprobante=parts.sin_comprobante,
                due_on=parts.due_on,
                payment_form=parts.payment_form,
                net_amount_minor=parts.net_amount_minor,
                status=settlement.status,
                settled_on=settlement.settled_on,
                payment_method=settlement.payment_method,
            )
        )
    return documents
