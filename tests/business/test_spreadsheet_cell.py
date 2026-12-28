"""One rule writes every text cell of a CSV: text stays text, also in a program
that splits the file on something other than commas."""

from __future__ import annotations

import csv
import io
from datetime import date
from itertools import product

import pytest
from argus.domain.business import export
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.reporting_file import build_file
from faker import Faker

from tests.business.test_business_export import (
    ACTIVITY,
    DRAFT,
    SOURCE,
    sheet_rows,
    snapshot,
    unpack,
)
from tests.business.test_records_file import report, row, source, table

fake = Faker("es")
fake.seed_instance(3041)

AS_TYPED = [
    "",
    "850.00",
    "1,180.00",
    "131234567",
    "001-1234567-8",
    "B0100000171",
    "2026-10-11",
    "11/10/2026",
    "809-555-0100",
    "(809) 555-0100",
    "04 - COMPRA A CREDITO",
    "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "Pago; 2 cuotas",
    "Pago;2 cuotas; saldo 0",
    "Tel. 809-555-0100; ext. 12",
    "Ferretería Ñandú | Santiago",
    "a=b; c=d",
    "compras@ejemplo.test; caja@ejemplo.test",
    'Dijo "sí"; luego pagó',
    "Entrada\tSalida",
    "Compras:\n- pan\n- leche",
    "Pagos:\n+1 809 555 0100",
    "Pagos;\r\n- pan",
    "\u00a0Pago",
    "Uno\n\ndos\r\ntres\rcuatro",
    "Tel. 809-555-0100; +1 829 555 0100",
    "Tel. 809-555-0100; +1 (829) 555-0100; oficina",
    "Tel;+1\u00a0829\u00a0555\u00a00100",
    "Descuento\t-100.00",
    "Descuento\t-1,100.00\tneto",
    "Descuento; -10%",
    "Descuento; -$50",
    "Total | -50",
    "Total; -50 | Santiago",
    "Total\t-50; Santiago",
    "Total; -50\nSantiago",
    "Total; -50\n",
    "Total;\t-50",
    "Suma;-1-1",
    "Suma;-(1)",
    "Compras:\n\t- pan",
    "Compras:\n\t\t- pan\n\t\t- leche",
    "Compras:\r\n\t- pan\r\n\t\t- leche",
    "Compras:\r\t- pan",
    "Compras:\n \t - pan",
    "Pagos:\n\t+1 809 555 0100",
]

ALREADY_MARKED = [
    ("-100.00", "'-100.00"),
    ("+1 809 555 0100", "'+1 809 555 0100"),
    ("=SUM(1,2)", "'=SUM(1,2)"),
    ("@SUM(1)", "'@SUM(1)"),
    ("  =1", "'  =1"),
    ("\n\n", "'\n\n"),
    ("\nhttps://ejemplo.test", "'\nhttps://ejemplo.test"),
]

MARKED = [
    ("Pago;=A1", "Pago;'=A1"),
    ("Pago; =A1", "Pago;' =A1"),
    ("Pago;+A1", "Pago;'+A1"),
    ("Pago;-A1", "Pago;'-A1"),
    ("Pago;@A1", "Pago;'@A1"),
    ("Pago\t=A1", "Pago\t'=A1"),
    ("Pago|=A1", "Pago|'=A1"),
    ("Pago|\u00a0-A1", "Pago|'\u00a0-A1"),
    ('Pago;"=A1"', 'Pago;\'"=A1"'),
    ("=A1;=A1;=A1", "'=A1;'=A1;'=A1"),
    (" \t=1", "' \t'=1"),
    ("Lista\n=HYPERLINK(A1);", "Lista\n'=HYPERLINK(A1);"),
    ("Lista\r\n=A1", "Lista\r\n'=A1"),
    ("Lista\r=A1", "Lista\r'=A1"),
    ("Lista\n  @A1", "Lista\n'  @A1"),
    ("Lista\n\t=A1", "Lista\n\t'=A1"),
    ("Lista\r\n\t\t@A1", "Lista\r\n\t\t'@A1"),
    ("Lista\n- pan\t-A1", "Lista\n- pan\t'-A1"),
    ("Colmado Duarte | @colmadoduarte", "Colmado Duarte |' @colmadoduarte"),
    ("Pago;+cmd|x", "Pago;'+cmd|x"),
    ("Pago\t-1+A1", "Pago\t'-1+A1"),
    ("Pago;-1+1", "Pago;'-1+1"),
    ("Pago;-(1)*A1", "Pago;'-(1)*A1"),
    ("Pago|-(1;A1)", "Pago|'-(1;A1)"),
    # A tab is a space in a cell that starts after `;` or `|`.
    ("Pago;-1\t*A1", "Pago;'-1\t*A1"),
    ("Pago;-(\tA1)", "Pago;'-(\tA1)"),
    ("Pago|\t-1\t*A1", "Pago|'\t-1\t*A1"),
]


@pytest.mark.parametrize(
    ("typed", "written"), [*((text, text) for text in AS_TYPED), *ALREADY_MARKED, *MARKED]
)
def test_the_cell_a_text_becomes(typed, written):
    assert export.spreadsheet_cell(typed) == written


@pytest.mark.parametrize(
    ("value", "written"), [(None, ""), (date(2026, 10, 11), "2026-10-11"), (12, "12")]
)
def test_other_values_are_written_as_before(value, written):
    assert export.spreadsheet_cell(value) == written


def _registros(text: str) -> bytes:
    record = row(fake, counterparty=text, note=text, fiscal_number=text)
    columns = ("note", "fiscal_number")
    choice = table(
        report(currencies=["DOP"]), columns, currencies="current", format="csv"
    )
    return build_file(source(record), choice).content


def _handover(text: str) -> bytes:
    draft = {
        "draft_id": str(DRAFT),
        "version": 1,
        "review_state": "open",
        "occurred_on": None,
        "reason": text,
    }
    archive = export.build_archive(snapshot(unresolved=(draft,)), lambda _: None)
    return unpack(archive)["unresolved.csv"]


@pytest.mark.parametrize("write", [_registros, _handover])
@pytest.mark.parametrize(
    ("split", "starts"),
    [
        (";", "=@+-"),
        ("\t", "=@+-"),
        ("|", "=@+-"),
        ("\n", "=@"),
        ("\r\n", "=@"),
        ("\r", "=@"),
    ],
)
def test_no_program_reads_a_formula_out_of_a_text(write, split, starts):
    for start, space, delimiter in product(starts, ("", " ", '"', ' "'), ",;\t|"):
        content = write(f"Pago{split}{space}{start}A1{split}fin").decode("utf-8-sig")
        lines = csv.reader(io.StringIO(content, newline=""), delimiter=delimiter)
        cells = [cell for line in lines for cell in line]
        assert not [cell for cell in cells if cell.lstrip().startswith(start)]


@pytest.mark.parametrize(
    ("typed", "csv_text", "sheet_text"),
    [
        (
            "Colmado Duarte | @colmadoduarte",
            "Colmado Duarte |' @colmadoduarte",
            "Colmado Duarte | @colmadoduarte",
        ),
        ("Lista\n=A1", "Lista\n'=A1", "Lista\n=A1"),
        ("=A1;=A1", "'=A1;'=A1", "'=A1;=A1"),
    ],
)
def test_only_a_csv_marks_a_character_after_a_separator(typed, csv_text, sheet_text):
    supplier = FiscalRecord(
        activity_id=str(ACTIVITY),
        activity_revision=1,
        draft_id=str(DRAFT),
        approved_revision=1,
        occurred_on=date(2026, 10, 11),
        amount="850.00",
        currency="DOP",
        kind="expense",
        document_type="recibo",
        facts=BusinessFacts(
            counterparty=Known(value=typed, origin="extracted", source_ids=(SOURCE,))
        ),
        declaration=None,
        source_ids=(),
    )
    archive = export.build_archive(snapshot(fiscal_records=(supplier,)), lambda _: None)
    files = unpack(archive)
    rows = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    column = rows[0].index("Proveedor")
    assert rows[1][column] == csv_text
    assert sheet_rows(files["records.xlsx"])[1][column] == sheet_text
