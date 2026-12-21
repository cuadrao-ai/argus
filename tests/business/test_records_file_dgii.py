"""606 spreadsheet formatting and RNC warnings in exported records."""

import csv
import hashlib
import io
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from argus.domain.business.dgii_columns import SALES_COLUMNS
from argus.domain.business.dgii_export import line_assessments
from argus.domain.business.reporting_file import (
    RecordsExport,
    build_file,
    summarize_export,
)
from argus.domain.business.reporting_projection import with_export_verdicts
from argus.domain.business.reporting_query import ReportRequestV2
from argus.domain.business.reporting_store import ExportSource
from faker import Faker

from tests.business.test_records_file import (
    NOW,
    SEPTEMBER,
    books,
    report,
    row,
    source,
    xlsx,
)
from tests.dgii import test_606_rule_table as rule_table
from tests.dgii.test_packet import period_records, practice_records


@pytest.mark.parametrize("format", ("xlsx", "csv"))
def test_606_spreadsheet_splits_dates_as_text_and_unpaid_dates_are_blank(faker, format):
    purchase = practice_records()[0]
    rows, approved = [], {}
    for index, paid_on in enumerate((date(2026, 9, 4), None), 1):
        projected = row(faker, fiscal_data="complete")
        rows.append(projected)
        approved[projected.linked_activity_ids[0]] = replace(
            purchase,
            activity_id=projected.linked_activity_ids[0],
            occurred_on=date(2026, 9, index + 3),
            declaration=purchase.declaration.model_copy(update={"paid_on": paid_on}),
        )
    built = build_file(
        source(*rows, approved=approved),
        RecordsExport(report=report(), mode="dgii", format=format),
    )
    if format == "xlsx":
        header, *lines = xlsx(built.content)
        headers = [value for _, value, _ in header]
        assert lines[0][5:9] == [("s", "202609", None), ("s", "04", None)] * 2
        assert lines[1][7:9] == [("blank", None, None)] * 2
    else:
        headers, *lines = csv.reader(io.StringIO(built.content.decode("utf-8-sig")))
        assert lines[0][5:9] == ["202609", "04"] * 2
        assert lines[1][7:9] == ["", ""]
    assert headers == [
        "RNC o Cédula",
        "Tipo Id",
        "Tipo Bienes y Servicios Comprados",
        "NCF",
        "NCF ó Documento Modificado",
        "Fecha Comprobante (AAAAMM)",
        "Fecha Comprobante (DD)",
        "Fecha Pago (AAAAMM)",
        "Fecha Pago (DD)",
        "Monto Facturado en Servicios",
        "Monto Facturado en Bienes",
        "Total Monto Facturado",
        "ITBIS Facturado",
        "ITBIS Retenido",
        "ITBIS sujeto a Proporcionalidad (Art. 349)",
        "ITBIS llevado al Costo",
        "ITBIS por Adelantar",
        "ITBIS percibido en compras",
        "Tipo de Retención en ISR",
        "Monto Retención Renta",
        "ISR Percibido en compras",
        "Impuesto Selectivo al Consumo",
        "Otros Impuesto/Tasas",
        "Monto Propina Legal",
        "Forma de Pago",
    ]


def warning_books(faker: Faker) -> ExportSource:
    from argus.domain.business.rnc_registry import RncRecord, RncRegistrySnapshot

    month = books()
    purchase = practice_records()[0]
    rows, approved = [], {}
    identities = (
        "1-01-00157-7",
        "101001577",
        "101010632",
        "101000015",
        "101001577",
        "101001577",
    )
    for index, identity in enumerate(identities):
        projected = row(
            faker,
            counterparty=f"Proveedor {index}",
            fiscal_data="missing" if index == 4 else None if index == 5 else "complete",
        )
        rows.append(projected)
        fiscal = purchase.facts.fiscal.model_copy(
            update={
                "rnc": purchase.facts.fiscal.rnc.model_copy(update={"value": identity})
            }
        )
        approved[projected.linked_activity_ids[0]] = replace(
            purchase,
            activity_id=projected.linked_activity_ids[0],
            facts=purchase.facts.model_copy(update={"fiscal": fiscal}),
        )
    registry = RncRegistrySnapshot(
        {
            "101001577": RncRecord(
                "101001577", "Suplidor registrado", None, "SUSPENDIDO", None, "no_activo"
            ),
            "101010632": None,
            "101000015": RncRecord(
                "101000015", "Activo", None, "ACTIVO", None, "verificado"
            ),
        }
    )
    selected = ExportSource(tuple(rows), approved, month.observed_at, registry)
    return selected


def test_rnc_notice_counts_exported_rows_and_groups_normalized_supplier_identity(faker):
    selected = warning_books(faker)
    preview = summarize_export(selected, report()).dgii
    assert (
        preview.record_count,
        preview.rnc_warning_count,
        preview.rnc_supplier_count,
    ) == (4, 3, 2)
    assert [supplier.model_dump() for supplier in preview.rnc_suppliers] == [
        {
            "name": "Suplidor registrado",
            "rnc": "101001577",
            "estado": "SUSPENDIDO",
            "status": "rnc_inactive",
            "record_count": 2,
        },
        {
            "name": "Proveedor 2",
            "rnc": "101010632",
            "estado": "sin verificar",
            "status": "rnc_unverified",
            "record_count": 1,
        },
    ]
    assert (
        build_file(selected, RecordsExport(report=report(), mode="dgii")).row_count == 4
    )
    active = replace(selected, records=(selected.records[3],))
    assert summarize_export(active, report()).dgii.rnc_warning_count == 0
    assert summarize_export(active, report()).dgii.rnc_suppliers == ()


def sales_books(faker):
    records, payload = period_records()
    assessments = line_assessments(
        records, rnc=payload["filer_rnc"], captured_on=NOW.date()
    )
    projected = tuple(
        row(
            faker,
            family="sale",
            stage="ready_for_export",
            currency="DOP",
            report_date=record.occurred_on,
            linked_activity_ids=(record.activity_id,),
        )
        for record in records
        if record.document_type == "venta"
    )
    return source(
        *with_export_verdicts(projected, assessments),
        approved={record.activity_id: record for record in records},
    )


@pytest.mark.parametrize("format", ("csv", "xlsx"))
def test_sales_dgii_file_uses_single_text_dates_and_matches_the_month_txt(faker, format):
    request = report(record_families=["sale"])
    built = build_file(
        sales_books(faker), RecordsExport(report=request, mode="dgii", format=format)
    )
    headers = [label for _, label in SALES_COLUMNS]
    reference = Path(__file__).parents[1] / "dgii/fixtures/period-202609-607.txt"
    expected = [line.split("|") for line in reference.read_text().splitlines()[1:]]
    assert built.row_count == len(expected) > 0
    if format == "csv":
        actual_headers, *actual = csv.reader(
            io.StringIO(built.content.decode("utf-8-sig"))
        )
        assert actual_headers == headers
        assert sorted(actual) == sorted(expected)
        return
    header, *lines = xlsx(built.content)
    assert [value for _, value, _ in header] == headers
    normalized = []
    for line in lines:
        cells = []
        for index, (kind, value, _) in enumerate(line):
            if kind == "n":
                assert index >= 7
                cells.append(f"{Decimal(value):.2f}")
            else:
                assert not value or index < 7
                cells.append(value or "")
        normalized.append(cells + [""] * (len(headers) - len(cells)))
    assert sorted(normalized) == sorted(expected)


def test_rnc_snapshot_copies_entries_and_preserves_misses():
    from argus.domain.business.rnc_registry import RncRegistrySnapshot

    entries = {"101001577": None}
    snapshot = RncRegistrySnapshot(entries)
    entries.clear()
    assert dict(snapshot.entries) == {"101001577": None}
    with pytest.raises(TypeError):
        snapshot.entries["101001577"] = None


def _tipo_id(record, code: str):  # noqa: ANN001, ANN202
    """``record`` with a supplier whose RNC or cédula states Tipo Id ``code``."""

    number = {"1": rule_table.SUPPLIER, "2": rule_table.PERSON}[code]
    rnc = record.facts.fiscal.rnc.model_copy(update={"value": number})
    fiscal = record.facts.fiscal.model_copy(update={"rnc": rnc})
    return replace(record, facts=record.facts.model_copy(update={"fiscal": fiscal}))


@pytest.mark.parametrize(
    ("form", "name", "code"),
    [
        *(("606", "income_withholding_type", f"{n:02}") for n in range(1, 10)),
        *(("606", "id_type", str(n)) for n in range(1, 3)),
    ],
)
def test_dgii_file_writes_the_withholding_income_and_id_codes_without_names(
    form, name, code
):
    from argus.domain.business.dgii_columns import COLUMNS

    month = books()
    approved = {
        key: (
            _tipo_id(record, code)
            if name == "id_type"
            else replace(
                record, declaration=record.declaration.model_copy(update={name: code})
            )
        )
        if record.declaration.form == form
        else record
        for key, record in month.approved.items()
    }
    request = report(record_families=["purchase"])
    built = build_file(
        replace(month, approved=approved),
        RecordsExport(report=request, mode="dgii", format="csv"),
    )
    headers, *lines = csv.reader(io.StringIO(built.content.decode("utf-8-sig")))
    column = headers.index(dict(COLUMNS[form])[name])
    assert lines
    assert {line[column] for line in lines} == {code}


#: The 606 files of the practice month, hashed at 5877fc650 before the name
#: column took Emisor and Cliente. A screen word must never reach these files.
DGII_FILES = {
    ("purchase", "csv"): (
        3,
        "06fd86335dbbcbdbd5da242f64e2e0f0c85b2f0f30323ac66a3d86694f4b7b67",
    ),
    ("purchase", "xlsx"): (
        3,
        "522622fd10960d89dd9570c92dd89e3596816572a58e56ed7bd05e80db76f9b0",
    ),
    ("sale", "csv"): (
        10,
        "64375259085cb032d22d2dc57ab356c79629c2c2f57897df8f9e05a52e25a04c",
    ),
    ("sale", "xlsx"): (
        10,
        "bc354e057ca3c4f8fb428e550ebaf4e087599bb925bc11bd0e624d8f94be914f",
    ),
}


@pytest.mark.parametrize("locale", ("es-419", "en"))
@pytest.mark.parametrize(("family", "format"), sorted(DGII_FILES))
def test_the_dgii_files_match_the_frozen_workbook_bytes(faker, family, format, locale):
    request = ReportRequestV2(filters={"period": SEPTEMBER, "record_families": [family]})
    built = build_file(
        sales_books(faker) if family == "sale" else books(),
        RecordsExport(report=request, mode="dgii", format=format), locale=locale
    )
    digest = hashlib.sha256(built.content).hexdigest()
    assert (built.row_count, digest) == DGII_FILES[family, format]
