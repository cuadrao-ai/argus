"""Ventas and the 607 use the same assessment of missing data."""

import csv
import io
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from argus.domain.business.actions import accepted_edit, approval
from argus.domain.business.authority import ActionError
from argus.domain.business.bandeja_group import (
    DraftStanding,
    confirmable_gaps,
    listo_gaps,
)
from argus.domain.business.contracts.dossier import BandejaStanding
from argus.domain.business.contracts.facts import Unknown
from argus.domain.business.dgii_columns import PAYMENT_BUCKETS, SALES_COLUMNS
from argus.domain.business.dgii_export import fiscal_manifest, line_assessments
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.fact_blockers import blockers
from argus.domain.business.month_close_store import not_ready_rows
from argus.domain.business.reporting import ReportIdentity
from argus.domain.business.reporting_file import (
    RecordsExport,
    build_file,
    summarize_export,
)
from argus.domain.business.reporting_projection import readiness, with_export_verdicts
from argus.domain.business.reporting_query import run_query
from argus.domain.business.reporting_store import ExportSource
from faker import Faker
from fastapi.testclient import TestClient

from tests.business.test_records_export_filename import (
    client as export_client,  # noqa: F401
)
from tests.business.test_records_file import FILER, NOW, report, row, source, xlsx
from tests.dgii.test_packet import practice_records


def sale_books(
    faker: Faker,
    *,
    amount: str = "11800.00",
    currency: str = "DOP",
    series: str = "B01",
    payment: str | None = "cash",
    income: str | None = "1",
    legacy_split: bool = False,
    itbis: str = "1800.00",
) -> tuple[ExportSource, FiscalRecord]:
    sale = practice_records()[4]
    identifier = faker.uuid4()
    number = series + faker.numerify("#" * (8 if series.startswith("B") else 10))
    fiscal = sale.facts.fiscal.model_copy(update={
        "ncf": sale.facts.fiscal.ncf.model_copy(update={"value": number}),
        "itbis": sale.facts.fiscal.itbis.model_copy(update={"value": itbis}),
    })
    facts = sale.facts.model_copy(update={
        "fiscal": fiscal,
        "amount": sale.facts.amount.model_copy(update={"value": amount}),
        "currency": sale.facts.currency.model_copy(update={"value": currency}),
    })
    buckets = dict.fromkeys(PAYMENT_BUCKETS)
    if legacy_split:
        buckets.update(cash="6000.00", bank=f"{Decimal(amount) - 6000:.2f}")
    elif payment is not None:
        buckets[payment] = amount
    declaration = sale.declaration.model_copy(update={
        **buckets, "billed_amount": "10000.00", "income_type": income,
    })
    sale = replace(
        sale, activity_id=identifier, amount=amount, currency=currency, facts=facts,
        declaration=declaration,
    )
    projected = row(
        faker, family="sale", fiscal_number=number, currency=currency,
        gross_amount=amount, stage="ready_for_export", report_date=sale.occurred_on,
        linked_activity_ids=(identifier,),
    )
    verdicts = line_assessments((sale,), rnc=FILER, captured_on=NOW.date())
    return source(
        *with_export_verdicts((projected,), verdicts), approved={identifier: sale},
    ), sale


@pytest.mark.parametrize(("total", "payment"), [
    ("11799.99", "bank"), ("11800.00", "cash"), ("11800.01", "card"),
])
def test_one_cent_sale_reaches_both_files_with_balanced_payment(faker, total, payment):
    books, sale = sale_books(faker, amount=total, payment=payment)
    query = report(record_families=["sale"])
    file = build_file(books, RecordsExport(report=query, mode="dgii", format="csv"))
    _headers, *csv_rows = csv.reader(io.StringIO(file.content.decode("utf-8-sig")))
    manifest, txt = fiscal_manifest(
        (sale,), rnc=FILER, business_name="", start=date(2026, 9, 1),
        end=date(2026, 9, 30), captured_on=NOW.date(),
    )
    assert csv_rows == [list(line) for line in txt["607"]]
    assert len(csv_rows) == 1
    assert manifest["totals_dop"]["607_detail_gross"] == "11800.00"
    assert manifest["totals_dop"]["sales_gross"] == total
    exported = dict(zip((key for key, _ in SALES_COLUMNS), csv_rows[0], strict=True))
    assert (exported["billed_amount"], exported["itbis"], exported[payment]) == (
        "10000.00", "1800.00", "11800.00",
    )
    workbook = build_file(books, RecordsExport(report=query, mode="dgii", format="xlsx"))
    _header, *cells = xlsx(workbook.content)
    assert len(cells) == 1
    excel_row = [
        f"{Decimal(value):.2f}" if kind == "n" else value or ""
        for kind, value, _ in cells[0]
    ]
    assert excel_row + [""] * (len(SALES_COLUMNS) - len(excel_row)) == csv_rows[0]
    assert getattr(sale.declaration, payment) == total


@pytest.mark.parametrize(("changes", "data", "reasons", "pending"), [
    ({"amount": "11799.98"}, "missing", ("amounts_mismatch",), 1),
    ({"amount": "11800.02"}, "missing", ("amounts_mismatch",), 1),
    ({"payment": None}, "missing", ("payment_method_missing",), 1),
    ({"income": None}, "missing", ("income_type_missing",), 1),
    ({"itbis": "10000.01"}, "missing", ("itbis_over_limit",), 1),
    ({"currency": "USD"}, "missing", (), 0),
    ({"series": "E31", "amount": "11800.02", "payment": None, "income": None}, None, (), 0),
    ({"series": "B02", "amount": "11800.02", "payment": None, "income": None}, None, (), 0),
    ({"legacy_split": True}, "complete", (), 0),
    ({"legacy_split": True, "amount": "11800.01"}, "missing", ("amounts_mismatch",), 1),
])
def test_sale_assessment_drives_row_counts_preview_and_revisar(faker, changes, data, reasons, pending):
    books, _ = sale_books(faker, **changes)
    query = report(record_families=["sale"], currencies=[changes.get("currency", "DOP")])
    (sale,) = books.records
    assert (sale.ready, sale.fiscal_data, sale.missing) == (not reasons, data, reasons)
    if pending:
        assert sale.export_missing == reasons[0]
    identity = ReportIdentity("business", "actor", "owner", "grant", "filters")
    listing = run_query(identity, books.records, query, NOW, matching_ids=set())
    assert listing.overview.not_ready == int(bool(reasons))
    assert sum(item["count"] for item in not_ready_rows(books.records)) == int(bool(reasons))
    assert summarize_export(books, query).dgii.pending_fiscal_count == pending
    revisar = run_query(
        identity, books.records,
        report(record_families=["sale"], currencies=["DOP"], fiscal_data="missing"),
        NOW, matching_ids=set(),
    )
    assert [item.missing for item in revisar.items] == ([reasons] if pending else [])


@pytest.mark.parametrize("family", ["purchase", "sale"])
def test_incomplete_workflow_uses_the_same_readiness(faker: Faker, family: str) -> None:
    projected = row(
        faker, family=family, fiscal_number="B0100000001",
        workflow_blockers=("possible_duplicate", "future_blocker"),
    )
    assert readiness(projected, None) == (False, ("duplicate", "detail_missing"))


@pytest.mark.parametrize("family,expected", [("purchase", "606"), ("sale", "607")])
def test_preview_offers_only_available_files(
    faker: Faker, family: str, expected: str | None
) -> None:
    preview = summarize_export(
        source(row(faker, family=family)), report(record_families=[family])
    )
    assert (preview.dgii.form if preview.dgii else None) == expected


@pytest.mark.parametrize("format", ["csv", "xlsx"])
def test_sales_dgii_export_downloads_a_file(
    export_client: TestClient,  # noqa: F811
    format: str,
) -> None:
    @export_client.app.middleware("http")
    async def request_id(request: Any, call_next: Any) -> Any:
        request.state.request_id = "synthetic-r8"
        return await call_next(request)

    response = export_client.post(
        "/reports/export",
        json={
            "report": report(record_families=["sale"]).model_dump(mode="json"),
            "mode": "dgii",
            "format": format,
        },
    )
    assert response.status_code == 200
    assert response.headers["content-disposition"].endswith(f".{format}")


def test_sale_cannot_be_approved_without_total(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = practice_records()[4].facts.model_copy(update={"amount": Unknown()})
    held = blockers(facts, ())
    assert any(item.code == "fact_required" and item.field == "amount" for item in held)
    sale = DraftStanding(
        draft_id=str(UUID(int=1)),
        version=1,
        document_type="venta",
        facts=facts,
        read="finished",
        read_attention=None,
        credit_note=False,
        ecf_failed=False,
        repeated=None,
        blockers=(),
        flags=(),
    )
    view = SimpleNamespace(
        approval_available=False,
        listo_gaps=listo_gaps(sale),
        confirmable=confirmable_gaps(sale),
        parts=(),
        bandeja_group=BandejaStanding(
            group="attention", reason="missing_amount", label="needs_attention"
        ),
        review_state="open",
    )
    monkeypatch.setattr(approval.mutations, "event_at", lambda *args: object())
    monkeypatch.setattr(approval.dossier, "dossier", lambda *args: view)
    tx: Any = object()
    with pytest.raises(ActionError) as refused:
        approval._reviewed_facts(tx, UUID(int=1), 1, "income", view.listo_gaps)
    result = refused.value.result
    assert (result.code, "missing_amount" in result.gaps) == ("not_listo", True)
    assert "missing_amount" not in result.confirmable


def test_accepted_sale_cannot_lose_total() -> None:
    before = practice_records()[4].facts
    after = before.model_copy(update={"amount": Unknown()})
    unused: Any = None
    with pytest.raises(ActionError) as refused:
        accepted_edit.revise_activity(
            unused, unused, before, after, "venta", None, unused
        )
    assert refused.value.result.code == "fact_required"


@pytest.mark.parametrize(
    "held,technical,expected",
    [
        ((), None, ()),
        (("possible_duplicate",), None, ("duplicate",)),
        (("fact_required",), None, ("detail_missing",)),
        ((), "report_effect_incomplete", ("detail_missing",)),
        (("possible_duplicate", "fact_required"), None, ("duplicate", "detail_missing")),
    ],
)
def test_purchase_readiness_remains_unchanged(
    faker: Faker, held: tuple[str, ...], technical: str | None, expected: tuple[str, ...]
) -> None:
    projected = row(faker, workflow_blockers=held, technical_state=technical)
    assert readiness(projected, None) == (not expected, expected)


@pytest.mark.parametrize("number", ["E310000000001", "B0200000001"])
def test_nonfiling_sale_is_never_pending(number: str) -> None:
    base = practice_records()[-1]
    record = replace(
        base,
        facts=base.facts.model_copy(
            update={
                "fiscal": base.facts.fiscal.model_copy(
                    update={
                        "ncf": base.facts.fiscal.ncf.model_copy(update={"value": number})
                    }
                )
            }
        ),
        declaration=base.declaration.model_copy(update={"income_type": None}),
    )
    verdicts = line_assessments((record,), rnc="199990013", captured_on=NOW.date())
    assert verdicts[record.activity_id].filing_excluded


def test_sale_identifier_type_uses_buyer_and_keeps_passport() -> None:
    from argus.domain.business.purchase_review import stated_id_type

    record = practice_records()[4]
    declaration = record.declaration.model_copy(update={"id_type": None})
    assert stated_id_type(record.facts, declaration).id_type == "1"
    passport = declaration.model_copy(update={"id_type": "3"})
    assert stated_id_type(record.facts, passport).id_type == "3"


def test_sale_without_declaration_needs_income_type_not_expense_type() -> None:
    record = replace(practice_records()[4], declaration=None)
    assessment = line_assessments((record,), rnc="199990013", captured_on=NOW.date())
    assert assessment[record.activity_id].missing == ("income_type_missing",)


def test_sale_suggestion_prefers_printed_payment_and_business_income_memory() -> None:
    from argus.domain.business.actions.dossier import best_suggestion

    assert best_suggestion("sale_payment", "card", lambda: "cash") == {
        "value": "card",
        "source": "receipt",
    }
    assert best_suggestion("sale_payment", None, lambda: "cash") == {
        "value": "cash",
        "source": "last_choice",
    }
    assert best_suggestion("income_type", "2", lambda: "1") == {
        "value": "1",
        "source": "last_choice",
    }
    assert best_suggestion("income_type", "2", lambda: None) is None


def test_credit_note_never_applies_a_sale_payment_suggestion() -> None:
    from argus.domain.business.amount_inheritance import LinkedSources, approved_from
    from argus.domain.business.contracts.dgii import DeclarationSuggestions

    record = practice_records()[4]
    fiscal = record.facts.fiscal.model_copy(
        update={"ncf": record.facts.fiscal.ncf.model_copy(update={"value": "B0400000001"})},
    )
    facts = record.facts.model_copy(update={"fiscal": fiscal})
    shown = DeclarationSuggestions.model_validate(
        {"sale_payment": {"value": "cash", "source": "receipt"}}
    )
    line = approved_from(
        facts, None, None, None, LinkedSources(suggestions=shown, sale=True)
    )
    assert line.cash is None


@pytest.mark.parametrize(("case", "expected"), [
    ("date_unread", ("missing_date",)),
    ("date_unread_no_declaration", ("income_type_missing", "missing_date")),
    ("no_ncf", ("missing_ncf",)),
    ("bad_ncf", ("invalid_ncf",)),
    ("bad_ncf_no_declaration", ("income_type_missing", "invalid_ncf")),
    ("no_client", ("missing_rnc",)),
    ("no_client_no_declaration", ("income_type_missing", "missing_rnc")),
    ("foreign_client", None),
    ("invalid_foreign_client", ("missing_rnc",)),
])
def test_the_sale_assessment_owns_the_projected_fiscal_facts(faker, case, expected):
    _, subject = sale_books(faker)
    if case.startswith("date_unread"):
        subject = replace(
            subject, facts=subject.facts.model_copy(update={"occurred_on": Unknown()}),
        )
    if case == "no_ncf":
        fiscal = subject.facts.fiscal.model_copy(update={"ncf": Unknown()})
        subject = replace(subject, facts=subject.facts.model_copy(update={"fiscal": fiscal}))
    if case.startswith("bad_ncf"):
        ncf = subject.facts.fiscal.ncf.model_copy(update={"value": "B01"})
        fiscal = subject.facts.fiscal.model_copy(update={"ncf": ncf})
        subject = replace(subject, facts=subject.facts.model_copy(update={"fiscal": fiscal}))
    if case.startswith("no_client"):
        fiscal = subject.facts.fiscal.model_copy(update={"rnc": Unknown()})
        subject = replace(subject, facts=subject.facts.model_copy(update={"fiscal": fiscal}))
    if case in ("foreign_client", "invalid_foreign_client"):
        identity = "XZ9876543" if case == "foreign_client" else "X"
        rnc = subject.facts.fiscal.rnc.model_copy(update={"value": identity})
        fiscal = subject.facts.fiscal.model_copy(update={"rnc": rnc})
        declaration = subject.declaration.model_copy(update={"id_type": "3"})
        subject = replace(
            subject, facts=subject.facts.model_copy(update={"fiscal": fiscal}),
            declaration=declaration,
        )
    if case.endswith("_no_declaration"):
        subject = replace(subject, declaration=None)
    verdict = line_assessments((subject,), rnc=FILER, captured_on=NOW.date())[subject.activity_id]
    row_without_projection_facts = row(
        faker, family="sale", stage="ready_for_export",
        linked_activity_ids=(subject.activity_id,),
    )
    assert verdict.missing == expected
    assert readiness(row_without_projection_facts, verdict)[0] is (expected is None)


@pytest.mark.parametrize(("kind", "consumer"), [("B01", False), ("B02", True)])
@pytest.mark.parametrize("dashed", [False, True], ids=["plain", "dashed"])
def test_own_rnc_never_supplies_a_required_sale_buyer(faker, kind, consumer, dashed):
    _, subject = sale_books(faker, series=kind)
    value = f"{FILER[:3]}-{FILER[3:8]}-{FILER[8]}" if dashed else FILER
    rnc = subject.facts.fiscal.rnc.model_copy(update={"value": value})
    fiscal = subject.facts.fiscal.model_copy(update={"rnc": rnc})
    subject = replace(subject, facts=subject.facts.model_copy(update={"fiscal": fiscal}))
    verdicts = line_assessments((subject,), rnc=FILER, captured_on=NOW.date())
    projected = row(
        faker, family="sale", stage="ready_for_export", counterparty_key=None,
        gross_amount=subject.amount, report_date=subject.occurred_on,
        linked_activity_ids=(subject.activity_id,),
    )
    (sale,) = with_export_verdicts((projected,), verdicts)
    expected = () if consumer else ("missing_rnc",)
    assert (sale.ready, sale.missing, sale.fiscal_data) == (
        consumer, expected, None if consumer else "missing",
    )
    manifest, lines = fiscal_manifest(
        (subject,), rnc=FILER, business_name="", start=date(2026, 9, 1),
        end=date(2026, 9, 30), captured_on=NOW.date(),
    )
    assert lines["607"] == []
    assert manifest["consumption_summary"]["count"] == int(consumer)
    books = source(sale, approved={subject.activity_id: subject})
    identity = ReportIdentity("business", "actor", "owner", "grant", "filters")
    query = report(record_families=["sale"], currencies=["DOP"])
    listing = run_query(identity, books.records, query, NOW, matching_ids=set())
    assert listing.overview.not_ready == int(not consumer)
    assert sum(item["count"] for item in not_ready_rows(books.records)) == int(not consumer)
    assert summarize_export(books, query).dgii.pending_fiscal_count == int(not consumer)
    revisar = run_query(
        identity, books.records,
        report(record_families=["sale"], currencies=["DOP"], fiscal_data="missing"),
        NOW, matching_ids=set(),
    )
    assert [item.missing for item in revisar.items] == ([] if consumer else [expected])
