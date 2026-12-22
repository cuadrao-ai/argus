"""Bounded, inert flat-file decoding. Values remain evidence, never postings.

No workbook evaluator, network client or filesystem extraction is used. Formula
workbooks are refused rather than trusting potentially stale cached amounts.
"""

from __future__ import annotations

import codecs
import csv
import io
import json
import posixpath
import re
import time
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET
from xml.parsers import expat

from argus.domain.ingestion.documents.models import DocumentExtractionError

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XML_MEDIA_TYPES = frozenset({"application/xml", "text/xml"})
FLAT_MEDIA_TYPES = frozenset({"text/plain", "text/csv", XLSX, *XML_MEDIA_TYPES})
MAX_XML_LEAVES = 2000
MAX_XML_DEPTH = 32
# The parser keeps every distinct name, spelled with its namespace. These are far
# above any known schema.
MAX_XML_NAMES = 8192
MAX_XML_NAMESPACE_BYTES = 512
MAX_XML_NAME_BYTES = 32 * 1024 * 1024
MAX_XML_ATTRIBUTES = 4096
# Tags and attributes of an e-CF, whose checks read it again as a tree.
MAX_ECF_MARKUP = 256 * 1024
MAX_TEXT_BYTES = 200_000
MAX_ROWS = 300
MAX_COLUMNS = 64
MAX_CELL_CHARS = 4096
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_ENTRY_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 100
MAX_SHEETS = 8
_CHUNK_BYTES = 64 * 1024
# An attribute takes at least four bytes, so a shorter tag is within its limit.
_LONG_TAG = re.compile(rb"<[^<]{%d,}" % (4 * MAX_XML_ATTRIBUTES))
_ATTRIBUTE = re.compile(rb"""([^"'=]*)=\s*("[^"]*"|'[^']*')""")
_WORKBOOK_PARTS = frozenset(
    {
        "[Content_Types].xml",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        "xl/styles.xml",
        "xl/sharedStrings.xml",
    }
)
_SHEET_FOLDER = "xl/worksheets/"
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
# Built-in Excel number formats that are calendar dates; time-only formats
# (18 to 21) never become a date.
_DATE_FORMATS = frozenset({"14", "15", "16", "17", "22"})


def _fail(code: str = "invalid_document") -> None:
    raise DocumentExtractionError(code)


def _text(content: bytes) -> str:
    if len(content) > MAX_TEXT_BYTES:
        _fail("document_text_limit")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeError:
        _fail()
    if any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        _fail()
    return text


def _longest_namespace(content: bytes) -> bytes:
    longest = b""
    found = content.find(b"xmlns")
    while found >= 0:
        # A tag holds no "<" of its own, and its attributes follow each other.
        position = content.rfind(b"<", 0, found) + 1
        end = content.find(b"<", found)
        if end < 0:
            end = len(content)
        while attribute := _ATTRIBUTE.match(content, position, end):
            if b"xmlns" in attribute[1] and len(attribute[2]) > len(longest):
                longest = attribute[2]
            position = attribute.end()
        found = content.find(b"xmlns", end)
    return longest


def _check_bytes(content: bytes) -> int:
    """Refuse what no XML source may hold, before it is parsed. Returns the most
    memory that its names can take, an estimate far above ordinary use."""

    # Requiring UTF-8 also prevents UTF-16 encodings concealing declarations.
    try:
        content.decode("utf-8")
    except UnicodeError:
        _fail()
    upper = content.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        _fail("unsupported_spreadsheet_content")
    namespace = _longest_namespace(content)
    if len(namespace) > MAX_XML_NAMESPACE_BYTES:
        _fail("document_row_limit")
    attributes = content.count(b"=")
    if attributes > MAX_XML_ATTRIBUTES and any(
        content.count(b"=", *tag.span()) > MAX_XML_ATTRIBUTES
        for tag in _LONG_TAG.finditer(content)
    ):
        _fail("document_row_limit")
    # One wide character makes every character of a name take four bytes.
    width = len(namespace) * (1 if namespace.isascii() else 4)
    return width * (content.count(b"<") + attributes)


def _scan(
    content: bytes,
    *,
    start: Callable[[str, dict[str, str]], None] | None = None,
    end: Callable[[str], None] | None = None,
    data: Callable[[str], None] | None = None,
) -> None:
    """Parse checked XML bytes to their end without keeping the elements."""

    parser = expat.ParserCreate("utf-8", "}")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data
    parser.buffer_text = True
    content = content.removeprefix(codecs.BOM_UTF8)
    names = parser.intern
    try:
        for at in range(0, len(content), _CHUNK_BYTES):
            parser.Parse(content[at : at + _CHUNK_BYTES], False)
            if len(names) > MAX_XML_NAMES:
                _fail("document_row_limit")
        parser.Parse(b"", True)
    except expat.ExpatError:
        _fail()


def _tree(content: bytes) -> ET.Element:
    try:
        return ET.fromstring(content.decode("utf-8-sig"))
    except ET.ParseError:
        _fail()


def _row(values: list[str]) -> str:
    if len(values) > MAX_COLUMNS or any(len(v) > MAX_CELL_CHARS for v in values):
        _fail("document_cell_limit")
    return json.dumps(values, ensure_ascii=False)


def flat_text(content: bytes, media_type: str) -> tuple[int, str]:
    """Pages and page-labelled text for a TXT, CSV, XLSX or XML source."""
    if media_type == "text/plain":
        return 1, _text(content)
    if media_type in XML_MEDIA_TYPES:
        return 1, _bounded(xml_text(content))
    if media_type == "text/csv":
        try:
            rows = []
            for row in csv.reader(io.StringIO(_text(content)), strict=True):
                if len(rows) >= MAX_ROWS:
                    _fail("document_row_limit")
                rows.append(_row(row))
            return 1, _bounded("Page 1 (CSV rows, including header):\n" + "\n".join(rows))
        except csv.Error:
            _fail()
    if media_type != XLSX:
        _fail("unsupported_media_type")
    try:
        return _workbook(content)
    except DocumentExtractionError:
        raise
    except (
        zipfile.BadZipFile,
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        ArithmeticError,
    ):
        _fail()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _XmlSource:
    """The root name of an XML source and every element with text, as (path,
    text) in document order; namespaces dropped from the path, attributes
    ignored. Bounded like a sheet."""

    def __init__(self, content: bytes) -> None:
        self.root = ""
        self.leaves: list[tuple[str, str]] = []
        self.names_total = False
        self.failure: str | None = None
        self._content = content
        self._path: list[str] = []
        self._text: list[str] = []
        self._open = False
        self._size = 0
        _check_bytes(content)
        _scan(content, start=self._start, end=self._end, data=self._text.append)

    def _start(self, tag: str, _attributes: dict[str, str]) -> None:
        if self._text:
            self._leaf()
        name = _local(tag)
        self._path.append(name)
        self._open = True
        if len(self._path) == 1:
            self.root = name
            markup = self._content.count(b"<") + self._content.count(b"=")
            if name == "ECF" and markup > MAX_ECF_MARKUP:
                _fail("document_row_limit")
        elif name == "MontoTotal":
            self.names_total = True
        if len(self._path) > MAX_XML_DEPTH:
            self.failure = self.failure or "document_row_limit"
            if len(self._path) > 100 * MAX_XML_DEPTH:
                _fail(self.failure)

    def _end(self, _tag: str) -> None:
        if self._text:
            self._leaf()
        self._open = False
        self._path.pop()

    def _leaf(self) -> None:
        """An element's own text ends at its first child or its end. Text after a
        child belongs to no path."""

        text = "".join(self._text).strip() if self._open else ""
        self._text.clear()
        # The first limit passed is the answer, once the rest is known to be XML.
        if not text or self.failure:
            return
        if len(text) > MAX_CELL_CHARS:
            self.failure = "document_cell_limit"
            return
        self._size += sum(map(len, self._path)) + len(text)
        # Past the text limit only the count goes on: too many rows is said first.
        self.leaves.append(
            ("", "") if self._size > MAX_TEXT_BYTES else ("/".join(self._path), text)
        )
        if len(self.leaves) > MAX_XML_LEAVES:
            self.failure = "document_row_limit"

    def checked(self) -> _XmlSource:
        if self.failure or self._size > MAX_TEXT_BYTES:
            _fail(self.failure or "document_text_limit")
        return self


def _ecf_summary(root: str, leaves: list[tuple[str, str]]) -> list[str]:
    """A DGII e-CF is issued in DOP: its MontoTotal is the amount paid in pesos
    and any OtraMoneda block is informational. Said first, from its own tags."""

    if root != "ECF":
        return []
    values = {}
    for path, text in leaves:
        values.setdefault(path.rsplit("/", 1)[-1], text)
    # The invoice-level other currency lives in the header's OtraMoneda block;
    # a line item may carry its own TipoMoneda, which is not the invoice's.
    other = {
        path.rsplit("/", 1)[-1]: text for path, text in leaves if "/OtraMoneda/" in path
    }
    if "MontoTotal" not in values:
        return []
    lines = [
        "DGII e-CF electronic invoice. Invoice currency: DOP.",
        f"Total paid in DOP (MontoTotal): {values['MontoTotal']}",
    ]
    if "MontoTotalOtraMoneda" in other:
        lines.append(
            f"Total in another currency, informational only"
            f" ({other.get('TipoMoneda', 'unknown')}, MontoTotalOtraMoneda):"
            f" {other['MontoTotalOtraMoneda']}"
        )
    for tag, label in (
        ("eNCF", "e-NCF"),
        ("RNCEmisor", "Issuer RNC"),
        ("RazonSocialEmisor", "Issuer name"),
        ("FechaEmision", "Issue date (DD-MM-YYYY)"),
        ("TotalITBIS", "ITBIS"),
        ("MontoPropinaLegal", "Propina legal"),
    ):
        if tag in values:
            lines.append(f"{label} ({tag}): {values[tag]}")
    return lines


def xml_text(content: bytes) -> str:
    """One page of `path: value` lines for an XML source, read inertly."""

    source = _XmlSource(content).checked()
    header = [
        "Page 1 (XML elements, path: value):",
        *_ecf_summary(source.root, source.leaves),
    ]
    return "\n".join([*header, *(f"{path}: {text}" for path, text in source.leaves)])


class _RootRead(Exception):
    pass


def is_ecf(content: bytes) -> bool:
    """Whether an XML source is a DGII e-CF, from its first tag alone."""

    names = []

    def started(tag: str, _attributes: dict[str, str]) -> None:
        names.append(_local(tag))
        raise _RootRead

    parser = expat.ParserCreate("utf-8", "}")
    parser.StartElementHandler = started
    try:
        parser.Parse(content.removeprefix(codecs.BOM_UTF8), True)
    except (_RootRead, expat.ExpatError):
        pass
    return names == ["ECF"]


def document_currency(content: bytes, media_type: str) -> str | None:
    """The currency a source names for itself: DOP for a DGII e-CF with a
    MontoTotal; None when the document does not say."""

    if media_type not in XML_MEDIA_TYPES:
        return None
    try:
        source = _XmlSource(content)
    except DocumentExtractionError:
        return None
    return "DOP" if source.root == "ECF" and source.names_total else None


def _bounded(text: str) -> str:
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        _fail("document_text_limit")
    return text


def _no_external_target(_tag: str, attributes: dict[str, str]) -> None:
    if attributes.get("TargetMode", "").lower() == "external":
        _fail("unsupported_spreadsheet_content")


def _is_read(name: str) -> bool:
    return name in _WORKBOOK_PARTS or name.startswith(_SHEET_FOLDER)


def _part_path(target: str) -> str:
    return posixpath.normpath(
        target.lstrip("/") if target.startswith("/") else "xl/" + target
    )


def _number_formats(root: ET.Element) -> tuple[list[str], dict[str | None, str]]:
    """The number format of each cell style, and the code of each custom format,
    cut where it already makes a cell too long."""

    return (
        [n.attrib.get("numFmtId", "0") for n in root.find(_NS + "cellXfs") or ()],
        {
            n.attrib.get("numFmtId"): n.attrib.get("formatCode", "")[: MAX_CELL_CHARS + 1]
            for n in root.iter(_NS + "numFmt")
        },
    )


def _workbook(content: bytes) -> tuple[int, str]:
    # Raw parts. One is read into elements at a time, when its turn comes.
    parts: dict[str, bytes] = {}
    unparsed: set[str] = set()
    try:
        return _read_workbook(content, parts, unparsed)
    except Exception:
        # A damaged part is the first thing to say, whatever else was found.
        for name in unparsed:
            _scan(parts[name])
        raise


def _read_workbook(
    content: bytes, documents: dict[str, bytes], unparsed: set[str]
) -> tuple[int, str]:
    def elements(name: str) -> ET.Element:
        unparsed.discard(name)
        return _tree(documents[name])

    deadline = time.monotonic() + 5
    # Each archive entry has this signature in the directory the reader loads whole.
    if content.count(b"PK\x01\x02") > 4 * MAX_ARCHIVE_ENTRIES:
        _fail("document_archive_limit")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entries = archive.infolist()
        names = [e.filename for e in entries]
        if len(entries) > MAX_ARCHIVE_ENTRIES or len(set(names)) != len(names):
            _fail("document_archive_limit")
        if sum(e.file_size for e in entries) > MAX_ARCHIVE_BYTES:
            _fail("document_archive_limit")
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in entry.filename:
                _fail()
            if entry.flag_bits & 1 or entry.compress_type not in (0, 8):
                _fail("unsupported_spreadsheet_content")
            if (
                entry.file_size > MAX_ENTRY_BYTES
                or entry.file_size > max(1, entry.compress_size) * 200
            ):
                _fail("document_archive_limit")
            if any(
                x in entry.filename.lower()
                for x in ("vbaproject", "externallinks/", "embeddings/", "activex/")
            ):
                _fail("unsupported_spreadsheet_content")
            if entry.is_dir():
                continue
            with archive.open(entry) as source:
                raw = source.read(MAX_ENTRY_BYTES + 1)
            if len(raw) > MAX_ENTRY_BYTES:
                _fail("document_archive_limit")
            if entry.filename.endswith((".xml", ".rels")):
                name_bytes = _check_bytes(raw)
                documents[entry.filename] = raw
                unparsed.add(entry.filename)
                if name_bytes > MAX_XML_NAME_BYTES or b"TargetMode" in raw:
                    _scan(raw, start=_no_external_target)
                if not _is_read(entry.filename):
                    _scan(raw)
                    unparsed.discard(entry.filename)
            if time.monotonic() > deadline:
                _fail("document_preparation_timeout")
        if "xl/workbook.xml" not in documents or "[Content_Types].xml" not in documents:
            _fail()
        content_types = elements("[Content_Types].xml")
        if not any(
            n.attrib.get("ContentType") == XLSX + ".main+xml" for n in content_types
        ):
            _fail("unsupported_spreadsheet_content")
        workbook = elements("xl/workbook.xml")
        if "xl/_rels/workbook.xml.rels" not in documents:
            _fail()
        targets = {
            n.attrib.get("Id"): _part_path(n.attrib.get("Target", ""))
            for n in elements("xl/_rels/workbook.xml.rels")
        }
        sheets = []
        sheet_count = 0
        for sheet in workbook.iter(_NS + "sheet"):
            rid = sheet.attrib.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            )
            path = targets.get(rid, "")
            if not path.startswith(_SHEET_FOLDER) or path not in documents:
                _fail("unsupported_spreadsheet_content")
            sheet_count += 1
            if sheet_count <= MAX_SHEETS:
                sheets.append((path, sheet.attrib.get("name", path)))
        if not 1 <= sheet_count <= MAX_SHEETS:
            _fail("document_page_limit")
        epoch = workbook.find(_NS + "workbookPr")
        date1904 = epoch is not None and epoch.attrib.get("date1904") in ("1", "true")
        # Only one part at a time stays in memory as elements.
        del content_types, workbook, epoch
        cell_styles, formats = (
            _number_formats(elements("xl/styles.xml"))
            if "xl/styles.xml" in documents
            else ([], {})
        )
        shared = (
            ["".join(n.itertext()) for n in elements("xl/sharedStrings.xml")]
            if "xl/sharedStrings.xml" in documents
            else []
        )
        if len(shared) > MAX_ROWS * MAX_COLUMNS or any(
            len(v) > MAX_CELL_CHARS for v in shared
        ):
            _fail("document_cell_limit")
        output = []
        count = 0
        size = 0
        for page, (name, label) in enumerate(sheets, 1):
            output.append(
                f"Page {page} (sheet {json.dumps(label)}; Excel date epoch {1904 if date1904 else 1900}; source cell references retained):"
            )
            for row in elements(name).iter(_NS + "row"):
                count += 1
                if count > MAX_ROWS:
                    _fail("document_row_limit")
                values = []
                too_wide = False
                for cell in row.findall(_NS + "c"):
                    if cell.find(_NS + "f") is not None:
                        _fail("spreadsheet_formula_unsupported")
                    value = cell.findtext(_NS + "v", "")
                    if cell.attrib.get("t") == "s":
                        index = int(value)
                        if index < 0:
                            _fail()
                        value = shared[index]
                    elif cell.attrib.get("t") == "inlineStr":
                        value = (
                            "".join(cell.find(_NS + "is").itertext())
                            if cell.find(_NS + "is") is not None
                            else ""
                        )
                    style = cell.attrib.get("s")
                    if style is not None:
                        style_index = int(style)
                        if not 0 <= style_index < len(cell_styles):
                            _fail()
                        format_id = cell_styles[style_index]
                        if (
                            cell.attrib.get("t", "n") == "n"
                            and value
                            and format_id in _DATE_FORMATS
                        ):
                            serial = Decimal(value)
                            if not serial.is_finite() or not 0 <= serial < 2958466:
                                _fail("unsupported_spreadsheet_content")
                            if not date1904 and 60 <= serial < 61:
                                _fail("unsupported_spreadsheet_content")
                            base = (
                                datetime(1904, 1, 1)
                                if date1904
                                else datetime(1899, 12, 30)
                            )
                            if not date1904 and serial < 60:
                                serial += 1
                            date = base + timedelta(days=float(serial))
                            value = (
                                date.date().isoformat()
                                if date.time().isoformat() == "00:00:00"
                                else date.isoformat()
                            )
                        elif format_id != "0":
                            value += f" [number format {format_id}: {formats.get(format_id, 'built-in')}]"
                    # A later cell may still have its own reason to be refused.
                    if not too_wide:
                        values.append(f"{cell.attrib.get('r', '?')}: {value}")
                        too_wide = (
                            len(values) > MAX_COLUMNS or len(values[-1]) > MAX_CELL_CHARS
                        )
                if too_wide:
                    _fail("document_cell_limit")
                # Past the text limit only the checks go on: too many rows is said first.
                if size <= MAX_TEXT_BYTES:
                    output.append(_row(values))
                    size += len(output[-1])
            if time.monotonic() > deadline:
                _fail("document_preparation_timeout")
        if size > MAX_TEXT_BYTES:
            _fail("document_text_limit")
        for name in unparsed:
            _scan(documents[name])
        return len(sheets), _bounded("\n".join(output))
