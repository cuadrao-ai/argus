import io
import itertools
import string
import zipfile
from pathlib import Path

import pytest
import xlsxwriter
from argus.domain.ingestion.documents.config import SOURCE_MEDIA_TYPES
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.preparation import prepare_document, validate_source
from argus.domain.ingestion.documents.tabular import (
    MAX_CELL_CHARS,
    MAX_COLUMNS,
    MAX_ENTRY_BYTES,
    MAX_ROWS,
    MAX_XML_LEAVES,
    read_flat,
)

from tests.peak_memory import peak_memory

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ECF = Path(__file__).parents[1] / "document_extraction_fixtures" / "hotel-ecf.xml"


def workbook(
    sheet='<row r="1"><c r="A1" t="inlineStr"><is><t>Receipt</t></is></c></row>',
    extra=None,
    compression=zipfile.ZIP_DEFLATED,
):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
        )
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="Expenses DOP" sheetId="1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            + sheet
            + "</sheetData></worksheet>",
        )
        if "xl/_rels/workbook.xml.rels" not in (extra or {}):
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            )
        for name, value in (extra or {}).items():
            archive.writestr(name, value)
    return stream.getvalue()


def test_every_accepted_source_type_has_a_download_suffix():
    assert SOURCE_MEDIA_TYPES == {
        "application/pdf": "pdf",
        "image/jpeg": "jpg",
        "image/png": "png",
        "text/plain": "txt",
        "text/csv": "csv",
        XLSX: "xlsx",
        "application/xml": "xml",
        "text/xml": "xml",
        "message/rfc822": "eml",
    }


@pytest.mark.parametrize(
    "content,media,expected",
    [
        (b"Compra en efectivo DOP 150", "text/plain", "DOP 150"),
        (b"date,amount,currency\n2026-10-09,150,DOP\n", "text/csv", "150"),
        pytest.param(workbook(), XLSX, "Receipt", id="workbook"),
        (ECF.read_bytes(), "text/xml", "E320000001234"),
        (
            b"<recibo><total>150</total><moneda>DOP</moneda></recibo>",
            "application/xml",
            "recibo/total: 150",
        ),
    ],
)
def test_flat_files_feed_shared_preparation_without_execution(content, media, expected):
    validate_source(content, media)
    prepared = prepare_document(content, media)
    assert prepared.pages == 1
    assert not prepared.images
    assert expected in prepared.text


def test_csv_rows_stay_separate_evidence_rows():
    content = (
        b"date,amount,merchant\n2026-10-09,150,Colmado\n2026-10-10,2300,Ferreteria\n"
    )
    prepared = prepare_document(content, "text/csv")
    assert prepared.text.startswith("Page 1 (CSV rows, including header):")
    assert '["2026-10-09", "150", "Colmado"]' in prepared.text
    assert '["2026-10-10", "2300", "Ferreteria"]' in prepared.text


@pytest.mark.parametrize(
    "content,media,code",
    [
        (b"\x00binary", "text/plain", "invalid_document"),
        (b"a,b\n" + b"1,2\n" * 301, "text/csv", "document_row_limit"),
        pytest.param(
            workbook('<row><c><f>WEBSERVICE("https://evil.test")</f><v>1</v></c></row>'),
            XLSX,
            "spreadsheet_formula_unsupported",
            id="formula",
        ),
        pytest.param(
            workbook(extra={"xl/vbaProject.bin": b"code"}),
            XLSX,
            "unsupported_spreadsheet_content",
            id="macro",
        ),
        pytest.param(
            workbook(extra={"../escape.xml": b"<x/>"}), XLSX, "invalid_document", id="path"
        ),
        (b"not a spreadsheet", XLSX, "invalid_document"),
        (
            b'<!DOCTYPE r [<!ENTITY e SYSTEM "file:///etc/passwd">]><r>&e;</r>',
            "text/xml",
            "unsupported_spreadsheet_content",
        ),
        (
            b'<?xml version="1.0"?><r><a>' + b"x" * 5000 + b"</a></r>",
            "text/xml",
            "document_cell_limit",
        ),
        (b"<r>" + b"<a>1</a>" * 2001 + b"</r>", "text/xml", "document_row_limit"),
        (b"<a>" * 33 + b"x" + b"</a>" * 33, "text/xml", "document_row_limit"),
        ("<r>\u00e9</r>".encode("utf-16"), "application/xml", "invalid_document"),
        (b"<r><unclosed></r>", "text/xml", "invalid_document"),
    ],
)
def test_unsafe_or_excessive_inputs_fail_before_capture(content, media, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(content, media)


@pytest.mark.parametrize(
    "extra,code",
    [
        (
            {"xl/sharedStrings.xml": '<!DOCTYPE x [<!ENTITY x "boom">]><sst>&x;</sst>'},
            "unsupported_spreadsheet_content",
        ),
        (
            {
                "xl/_rels/workbook.xml.rels": '<Relationships><Relationship TargetMode="External" Target="https://example.test"/></Relationships>'
            },
            "unsupported_spreadsheet_content",
        ),
        ({"xl/padding.xml": "<x>" + "a" * 100000 + "</x>"}, "document_archive_limit"),
    ],
)
def test_archive_payloads_are_not_trusted(extra, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(workbook(extra=extra), XLSX)


@pytest.mark.parametrize(
    "epoch,serial,expected",
    [(False, "45292", "2024-01-01"), (True, "43830", "2024-01-01")],
)
def test_workbook_date_styles_and_sheet_currency_are_retained(epoch, serial, expected):
    # Rewrite just workbookPr to exercise both Excel date systems.
    raw = workbook(
        sheet=f'<row><c r="A1" s="0"><v>{serial}</v></c></row>',
        extra={
            "xl/styles.xml": '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="14"/></cellXfs></styleSheet>'
        },
    )
    stream = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as original,
        zipfile.ZipFile(stream, "w") as archive,
    ):
        for entry in original.infolist():
            content = original.read(entry)
            if entry.filename == "xl/workbook.xml":
                content = content.replace(
                    b"<sheets>", f'<workbookPr date1904="{int(epoch)}"/><sheets>'.encode()
                )
            archive.writestr(entry.filename, content)
    prepared = prepare_document(stream.getvalue(), XLSX)
    assert expected in prepared.text
    assert "Expenses DOP" in prepared.text


def test_spreadsheet_honors_configured_page_budget():
    from argus.domain.ingestion.documents.config import DocumentExtractionSettings

    raw = workbook()
    stream = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as original,
        zipfile.ZipFile(stream, "w") as archive,
    ):
        for entry in original.infolist():
            content = original.read(entry)
            if entry.filename == "xl/workbook.xml":
                content = content.replace(
                    b"</sheets>",
                    b'<sheet name="Second" sheetId="2" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rId2"/></sheets>',
                )
            if entry.filename == "xl/_rels/workbook.xml.rels":
                content = content.replace(
                    b"</Relationships>",
                    b'<Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>',
                )
            archive.writestr(entry.filename, content)
        archive.writestr(
            "xl/worksheets/sheet2.xml", original.read("xl/worksheets/sheet1.xml")
        )
    with pytest.raises(DocumentExtractionError, match="document_page_limit"):
        prepare_document(stream.getvalue(), XLSX, DocumentExtractionSettings(max_pages=1))


def test_time_only_excel_style_does_not_invent_a_calendar_date():
    raw = workbook(
        sheet='<row><c r="A1" s="0"><v>0.5</v></c></row>',
        extra={
            "xl/styles.xml": '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="20"/></cellXfs></styleSheet>'
        },
    )
    prepared = prepare_document(raw, XLSX)
    assert "0.5 [number format 20:" in prepared.text
    assert "1899-" not in prepared.text
    assert "1900-" not in prepared.text


def test_an_ecf_says_its_dop_total_first_and_its_other_currency_as_informational():
    text = read_flat(ECF.read_bytes(), "text/xml").text
    lines = text.splitlines()
    assert lines[0] == "Page 1 (XML elements, path: value):"
    assert lines[1] == "DGII e-CF electronic invoice. Invoice currency: DOP."
    assert lines[2] == "Total paid in DOP (MontoTotal): 33254.91"
    assert lines[3] == (
        "Total in another currency, informational only (USD, MontoTotalOtraMoneda): 567.30"
    )
    assert "e-NCF (eNCF): E320000001234" in lines
    assert "Issuer RNC (RNCEmisor): 131111222" in lines
    assert "ITBIS (TotalITBIS): 4676.47" in lines
    assert "Propina legal (MontoPropinaLegal): 2598.04" in lines
    # Every element stays as evidence, in document order, with its path.
    assert "ECF/Encabezado/Totales/MontoTotal: 33254.91" in lines
    assert "ECF/DetallesItems/Item/NombreItem: Room Charge" in lines
    assert lines.index("ECF/DetallesItems/Item/NombreItem: Room Charge") < lines.index(
        "ECF/DetallesItems/Item/NombreItem: Minibar"
    )
    assert read_flat(ECF.read_bytes(), "text/xml").currency == "DOP"


def test_a_plain_xml_names_no_currency_and_keeps_only_its_elements():
    content = b"<recibo><comercio>Colmado</comercio><total>150</total></recibo>"
    assert read_flat(content, "application/xml").currency is None
    assert read_flat(content, "text/plain").currency is None
    assert read_flat(content, "text/xml").text.splitlines() == [
        "Page 1 (XML elements, path: value):",
        "recibo/comercio: Colmado",
        "recibo/total: 150",
    ]
    # An e-CF root without a MontoTotal names nothing either.
    assert read_flat(b"<ECF><Encabezado/></ECF>", "text/xml").currency is None


def test_xml_nesting_is_capped_before_its_paths_grow_quadratic():
    from argus.domain.ingestion.documents.tabular import MAX_XML_DEPTH

    nested = b"<a>" * MAX_XML_DEPTH + b"x" + b"</a>" * MAX_XML_DEPTH
    assert read_flat(nested, "text/xml").text.splitlines()[-1].endswith(": x")
    with pytest.raises(DocumentExtractionError, match="document_row_limit"):
        read_flat(
            b"<a>" * (MAX_XML_DEPTH + 1) + b"x" + b"</a>" * (MAX_XML_DEPTH + 1),
            "text/xml",
        )


def test_the_ecf_summary_takes_the_invoice_level_other_currency():
    content = (
        b"<ECF><Encabezado><Totales><MontoTotal>100.00</MontoTotal></Totales>"
        b"<OtraMoneda><TipoMoneda>USD</TipoMoneda><MontoTotalOtraMoneda>1.70</MontoTotalOtraMoneda></OtraMoneda>"
        b"</Encabezado><DetallesItems><Item><TipoMoneda>EUR</TipoMoneda></Item></DetallesItems></ECF>"
    )
    lines = read_flat(content, "text/xml").text.splitlines()
    assert lines[3] == (
        "Total in another currency, informational only (USD, MontoTotalOtraMoneda): 1.70"
    )


def _distinct_names(count):
    letters = itertools.product(string.ascii_lowercase, repeat=4)
    return ["".join(name) for name in itertools.islice(letters, count)]


MEGABYTE = 1024 * 1024
LONG_NAME = "n" * 50_000
SPREADSHEET = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


@pytest.mark.parametrize(
    "content,code",
    [
        pytest.param(
            "<ECF>" + "<a/>" * 400_000 + "</ECF>", "document_row_limit", id="invoice-tags"
        ),
        pytest.param(
            "<r>" + "".join(f"<{name}/>" for name in _distinct_names(200_000)) + "</r>",
            "document_row_limit",
            id="names",
        ),
        pytest.param("<a>" * 200_000, "document_row_limit", id="depth"),
        pytest.param(
            "<r " + " ".join(f'{name}=""' for name in _distinct_names(320_000)) + "/>",
            "document_row_limit",
            id="attributes",
        ),
        pytest.param(
            f"<{LONG_NAME}>" + "<a>1</a>" * MAX_XML_LEAVES + f"</{LONG_NAME}>",
            "document_text_limit",
            id="long-path",
        ),
        pytest.param(
            f'<r xmlns="{LONG_NAME}">'
            + "".join(f"<{name}/>" for name in _distinct_names(2_000))
            + "</r>",
            "document_row_limit",
            id="long-namespace",
        ),
        pytest.param(
            f"<r other='xmlns=\"\"' xmlns:x = '{LONG_NAME}'>"
            + "".join(f"<x:{name}/>" for name in _distinct_names(2_000))
            + "</r>",
            "document_row_limit",
            id="long-namespace-after-another-attribute",
        ),
    ],
)
def test_an_xml_source_is_refused_within_its_limits(content, code):
    source = content.encode()

    def read():
        with pytest.raises(DocumentExtractionError, match=code):
            validate_source(source, "text/xml")

    assert peak_memory(read) < 4 * MEGABYTE


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(f"<{LONG_NAME}>" + "<a/>" * 2_000 + f"</{LONG_NAME}>", id="long-name"),
        pytest.param("<r>" + "<a b='1'/>" * 200_000 + "</r>", id="tags"),
        pytest.param(
            f"<r xmlns='ñ{'n' * 300}'>"
            + "".join(f"<{name}/>" for name in _distinct_names(4_000))
            + "</r>",
            id="names",
        ),
    ],
)
def test_xml_elements_without_text_are_read_and_not_kept(source):
    source = source.encode()
    assert peak_memory(lambda: validate_source(source, "text/xml")) < 6 * MEGABYTE


@pytest.mark.parametrize(
    "content,code",
    [
        # Past the text limit too, long before the last row.
        pytest.param(
            "<r>" + ("<line>" + "x" * 200 + "</line>") * 2_100 + "</r>",
            "document_row_limit",
            id="long-rows",
        ),
        pytest.param(
            "<r>" + ("<line>" + "x" * 200 + "</line>") * 1_900 + "</r>",
            "document_text_limit",
            id="long-text",
        ),
        pytest.param(
            "<r>" + "<a>1</a>" * 2_100 + "</b>", "invalid_document", id="rows-not-closed"
        ),
        pytest.param(
            "<a>" * 40 + "1" + "</a>" * 39, "invalid_document", id="depth-not-closed"
        ),
        pytest.param("<r><x:a>1</x:a></r>", "invalid_document", id="prefix-not-declared"),
    ],
)
def test_an_xml_source_keeps_its_answer_past_several_limits(content, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(content.encode(), "text/xml")


def test_a_long_electronic_invoice_is_read_whole():
    items = 390
    lines = "".join(
        f"""
      <Item>
        <NumeroLinea>{n}</NumeroLinea><NombreItem>Artículo {n}</NombreItem>
        <CantidadItem>1.00</CantidadItem><PrecioUnitarioItem>10.00</PrecioUnitarioItem>
        <TablaImpuestoAdicional/><MontoItem>10.00</MontoItem>
      </Item>"""
        for n in range(1, items + 1)
    )
    source = (
        '<?xml version="1.0" encoding="utf-8"?>\n<!-- factura -->\n'
        '<ECF xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<Encabezado><Totales><MontoTotal>{items * 10}.00</MontoTotal></Totales>"
        f"</Encabezado><DetallesItems>{lines}</DetallesItems>"
        f"<Signature xmlns='http://www.w3.org/2000/09/xmldsig#'><X509Certificate>{'A' * MAX_CELL_CHARS}"
        "</X509Certificate></Signature></ECF>"
    ).encode()
    prepared = prepare_document(source, "text/xml")
    assert prepared.document_currency == "DOP"
    assert prepared.text.count("ECF/DetallesItems/Item/MontoItem: 10.00") == items
    assert f"ECF/DetallesItems/Item/NombreItem: Artículo {items}" in prepared.text


@pytest.mark.parametrize(
    "sheet,extra,code",
    [
        pytest.param(
            "<row>" + '<c s="0"/>' * 5_000 + "</row>",
            {
                "xl/styles.xml": f'<styleSheet {SPREADSHEET}><numFmts><numFmt numFmtId="200" formatCode="{LONG_NAME}"/></numFmts><cellXfs><xf numFmtId="200"/></cellXfs></styleSheet>'
            },
            "document_cell_limit",
            id="long-format",
        ),
        pytest.param(
            "<row>" + '<c t="s"><v>0</v></c>' * 20_000 + "</row>",
            {
                "xl/sharedStrings.xml": f"<sst {SPREADSHEET}><si><t>{'x' * 4_000}</t></si></sst>"
            },
            "document_cell_limit",
            id="wide-row",
        ),
        pytest.param(
            ("<row>" + '<c t="s"><v>0</v></c>' * MAX_COLUMNS + "</row>") * MAX_ROWS,
            {
                "xl/sharedStrings.xml": f"<sst {SPREADSHEET}><si><t>{'x' * 4_000}</t></si></sst>"
            },
            "document_text_limit",
            id="repeated-text",
        ),
        pytest.param(
            "",
            {f"part{n}": b"" for n in range(60_000)},
            "document_archive_limit",
            id="many-parts",
        ),
    ],
)
def test_a_workbook_is_refused_within_its_limits(sheet, extra, code):
    source = workbook(sheet, extra, zipfile.ZIP_STORED)

    def read():
        with pytest.raises(DocumentExtractionError, match=code):
            validate_source(source, XLSX)

    # One part of the largest size, its text and the elements kept from it.
    assert peak_memory(read) < 24 * MEGABYTE


PIVOT = (
    f'<pivotCacheRecords {SPREADSHEET} count="20000">'
    + ("<r>" + '<x v="12"/>' * 7 + '<n v="1500.5"/></r>') * 20_000
    + "</pivotCacheRecords>"
)


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({"xl/pivotCache/pivotCacheRecords1.xml": PIVOT}, id="pivot-table"),
        pytest.param(
            {
                f"xl/worksheets/extra{n}.xml": "<r>" + "<a/>" * 400_000 + "</r>"
                for n in range(3)
            },
            id="unused-sheets",
        ),
    ],
)
def test_a_workbook_part_that_is_not_read_is_checked_and_not_kept(extra):
    source = workbook(extra=extra, compression=zipfile.ZIP_STORED)
    # The parts themselves and little more.
    parts = sum(map(len, extra.values()))
    assert peak_memory(lambda: validate_source(source, XLSX)) < parts + 8 * MEGABYTE


@pytest.mark.parametrize("folder", ["xl/pivotCache", "xl/worksheets"])
@pytest.mark.parametrize(
    "part,code",
    [
        ("<r><a TargetMode='External'/></r>", "unsupported_spreadsheet_content"),
        ("<r><a TargetMode='Ext&#101;rnal'/></r>", "unsupported_spreadsheet_content"),
        ("<!DOCTYPE r><r/>", "unsupported_spreadsheet_content"),
        ("<r><a></r>", "invalid_document"),
        ("<r><x:a/></r>", "invalid_document"),
        ("<r><a TargetMode='External'></r>", "invalid_document"),
        (b"<r>\xff</r>", "invalid_document"),
    ],
)
def test_a_workbook_part_that_is_not_read_is_still_checked(folder, part, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(workbook(extra={f"{folder}/other.xml": part}), XLSX)


def _written(rows, columns, value="Producto de prueba {} {}", formula=False, sheets=1):
    """A workbook saved by a spreadsheet writer, with styles and shared texts."""

    stream = io.BytesIO()
    with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
        money = book.add_format({"num_format": "#,##0.00", "border": 1, "bold": True})
        day = book.add_format({"num_format": 14, "bg_color": "#FFEEAA"})
        for _ in range(sheets):
            sheet = book.add_worksheet()
            sheet.set_column(0, columns, 14)
            for row in range(rows):
                for column in range(columns):
                    if column % 4 == 1:
                        sheet.write_number(row, column, row * 1.5, money)
                    elif column % 4 == 2:
                        sheet.write_number(row, column, 45_000 + row, day)
                    else:
                        sheet.write_string(row, column, value.format(row, column))
            if formula:
                sheet.write_formula(rows - 1, columns - 1, "=SUM(B1:B9)")
    return stream.getvalue()


def test_large_workbooks_from_a_spreadsheet_writer_are_read_whole():
    prepared = prepare_document(_written(290, 8), XLSX)
    assert prepared.text.count("Producto de prueba") == 290 * 4
    assert "2023-03-15" in prepared.text
    many = prepare_document(_written(30, 20, sheets=8), XLSX)
    assert (many.pages, many.text.count("Producto de prueba")) == (8, 8 * 30 * 10)


@pytest.mark.parametrize(
    "source,code",
    [
        # Each is past the text limit as well, before its own reason is reached.
        (lambda: _written(400, 20), "document_row_limit"),
        (lambda: _written(1_000, 20), "document_row_limit"),
        (lambda: _written(290, 24, formula=True), "spreadsheet_formula_unsupported"),
        (lambda: _written(290, 24), "document_text_limit"),
        (lambda: _written(1, 70, formula=True), "spreadsheet_formula_unsupported"),
        (lambda: _written(20, 70), "document_cell_limit"),
        (lambda: _written(2, 2, sheets=9), "document_page_limit"),
    ],
)
def test_a_workbook_keeps_its_answer_past_several_limits(source, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(source(), XLSX)


def test_a_date_cell_without_a_number_is_refused():
    styles = f'<styleSheet {SPREADSHEET}><cellXfs><xf numFmtId="14"/></cellXfs></styleSheet>'
    source = workbook('<row><c s="0"><v>hoy</v></c></row>', {"xl/styles.xml": styles})
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        validate_source(source, XLSX)


def test_a_workbook_part_longer_than_it_declares_is_refused():
    declared = 1_000
    name = b"xl/long.xml"
    text = b"<x>" + b"y" * (MAX_ENTRY_BYTES * 4) + b"</x>"
    source = bytearray(workbook(extra={name.decode(): text}))
    # The size is in the entry's own header and, last, in the archive directory.
    source[source.index(name) - 8 : source.index(name) - 4] = declared.to_bytes(4, "little")
    listed = source.rindex(name) - 22
    source[listed : listed + 4] = declared.to_bytes(4, "little")

    def read():
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            validate_source(bytes(source), XLSX)

    assert peak_memory(read) < 3 * MAX_ENTRY_BYTES


@pytest.mark.parametrize("part", ["xl/worksheets/sheet1.xml", "xl/media/note.xml"])
def test_a_workbook_part_with_damaged_data_is_refused(part):
    source = bytearray(
        workbook(extra={"xl/media/note.xml": b"<x>" + b"y" * 99 + b"</x>"})
    )
    # Compressed data starts right after the name; no kind of block starts like this.
    source[source.index(part.encode()) + len(part)] = 0xFF
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        validate_source(bytes(source), XLSX)


@pytest.mark.parametrize("inline", [True, False])
def test_a_workbook_at_the_row_and_column_limits_is_read_whole(inline):
    if inline:
        cell = '<c t="inlineStr"><is><t>1</t></is></c>'
        cells = [cell] * (MAX_ROWS * MAX_COLUMNS)
        extra = {}
    else:
        cells = [
            f'<c s="0" t="s"><v>{n}</v></c>' for n in range(MAX_ROWS * MAX_COLUMNS)
        ]
        texts = '<si><t xml:space="preserve">1</t></si>' * len(cells)
        extra = {
            "xl/sharedStrings.xml": f"<sst {SPREADSHEET}>{texts}</sst>",
            "xl/styles.xml": f'<styleSheet {SPREADSHEET}><cellXfs><xf numFmtId="0"/></cellXfs></styleSheet>',
        }
    rows = "".join(
        f'<row spans="1:{MAX_COLUMNS}">' + "".join(row) + "</row>"
        for row in itertools.batched(cells, MAX_COLUMNS)
    )
    prepared = prepare_document(workbook(rows, extra, zipfile.ZIP_STORED), XLSX)
    assert prepared.text.count('"?: 1"') == MAX_ROWS * MAX_COLUMNS
