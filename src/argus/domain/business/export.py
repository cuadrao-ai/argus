from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

import xlsxwriter

from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.dgii import PurchaseDeclaration, money_text
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    Known,
    personal_mark_admits,
)
from argus.domain.business.dgii_export import fiscal_manifest
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.document_type import SALE, direction
from argus.domain.business.ledger import business_day, occurred_on
from argus.domain.business.month_close import document_settlement
from argus.domain.business.purchase_review import net_amount
from argus.domain.business.rnc_registry import (
    RncRegistry,
    registry_snapshot,
)
from argus.domain.ingestion.reconcile.store_postgres import listed_event
from argus.domain.store import utcnow

if TYPE_CHECKING:
    from psycopg import Cursor

    from argus.domain.business.authority import ActionContext, BusinessAuthority
    from argus.domain.ingestion.documents.objects import SourceObjects
    from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore

MAX_ROWS = 1000
MAX_SOURCES = 1000
MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
COLUMNS = (
    "activity_id",
    "activity_revision",
    "kind",
    "occurred_on",
    "occurred_at",
    "time_zone",
    "recorded_at",
    "amount",
    "amount_minor",
    "currency",
    "funding",
    "account_ids",
    "note",
    "category_id",
    "draft_ids",
    "source_ids",
    # The owner's Personal mark, the fiscal number the draft carries (ncf, ecf)
    # and the accountant's 606 answer (yes, no); empty when not applicable.
    "personal",
    "fiscal_value",
    "include_606",
)
# The accountant's sheet, in this order. The internal columns go to a second
# sheet without the note.
SHEET_COLUMNS = (
    "Fecha",
    "Proveedor",
    "RNC",
    "NCF",
    "Tipo de gasto",
    "Forma de pago",
    "Subtotal",
    "ITBIS",
    "Total",
    "Moneda",
    "Estado",
    "Pago",
)
ID_COLUMNS = tuple(column for column in COLUMNS if column != "note")
UNRESOLVED_COLUMNS = ("draft_id", "version", "review_state", "occurred_on", "reason")
PERSONAL_COLUMNS = ("Registro", "Fecha", "Total", "Moneda", "Originales")


class ExportLimit(ValueError):
    pass


class OriginalUnavailable(Exception):
    pass


@dataclass(frozen=True)
class ExportPeriod:
    start: date
    end: date

    def __post_init__(self) -> None:
        if not 0 <= (self.end - self.start).days <= 365:
            raise ValueError("export_period_must_be_1_to_366_days")


@dataclass(frozen=True)
class ExportSource:
    source_id: UUID
    draft_ids: tuple[UUID, ...]
    activity_ids: tuple[UUID, ...]
    kind: str
    filename: str | None = None
    media_type: str | None = None
    text: str | None = None
    connection_id: UUID | None = None
    expected_sha256: str | None = None
    original_sha256: str | None = None


@dataclass(frozen=True)
class ExportSnapshot:
    period: ExportPeriod
    activities: tuple[Mapping[str, Any], ...]
    sources: tuple[ExportSource, ...]
    unresolved: tuple[Mapping[str, Any], ...]
    captured_at: datetime
    fiscal_records: tuple[FiscalRecord, ...] = ()
    business_rnc: str | None = None
    business_name: str = ""
    # Stored settlement rows by activity id, read with the declarations under
    # the owner lock. Month close and bank matching write them.
    settlements: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class ExportPackage:
    """The handover ZIP and the snapshot facts its download is named from."""

    content: bytes
    business_name: str
    business_rnc: str | None
    captured_at: datetime


@dataclass(frozen=True)
class WindowSelection:
    """What one period's export holds, before any original is read."""

    activity_ids: frozenset[UUID]
    #: Drafts whose linked sources the archive lists.
    draft_ids: frozenset[UUID]
    unresolved: tuple[dict[str, Any], ...]


def select_window(
    activities: Sequence[Mapping[str, Any]],
    drafts: Sequence[Mapping[str, Any]],
    period: ExportPeriod,
) -> WindowSelection:
    """The records dated in the period, and the drafts whose sources go with
    them: each selected record's own, every open draft dated in the period and
    every open draft with no known date."""
    from argus.domain.business.contracts.facts import BusinessResolution, Known

    activity_ids = frozenset(
        UUID(str(a["activity_id"]))
        for a in activities
        if period.start <= occurred_on(a) <= period.end
    )
    unresolved = []
    selected_drafts = set()
    for draft in drafts:
        if draft["activity_id"] in activity_ids:
            selected_drafts.add(draft["id"])
        if draft["activity_id"] or draft["state"] not in {"open", "accepting"}:
            continue
        typed = (draft["resolution"] or {}).get("business")
        facts = BusinessResolution.model_validate(typed).facts if typed else None
        day = (
            facts.occurred_on.value
            if facts and isinstance(facts.occurred_on, Known)
            else None
        )
        if day is not None and not period.start <= day <= period.end:
            continue
        selected_drafts.add(draft["id"])
        unresolved.append(
            {
                "draft_id": str(draft["id"]),
                "version": draft["version"],
                "review_state": draft["state"],
                "occurred_on": _text(day) or None,
                "reason": "draft_not_prepared"
                if facts is None
                else ("date_unknown" if day is None else "not_recorded"),
            }
        )
    return WindowSelection(activity_ids, frozenset(selected_drafts), tuple(unresolved))


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _formula_start(space: str, digit: str, end: str) -> str:
    """`=`, `@`, or a sign that starts anything but a plain number."""

    number = rf"(?:{digit}|\({digit}*+\))*+"
    return rf'(?=(?:"|{space})*+(?:[=@]|[+\-](?!{number}(?:[{end}]|\Z))))'


#: Where a program that splits a CSV on `;`, a tab or `|` can start a formula. A sign
#: that starts a line is a list. After `;` or `|` a tab is a space inside the cell.
_SPLIT_FORMULA = re.compile(
    r"([\r\n][^\S\r\n]*+[+\-])"
    r'|[\r\n](?=(?:"|[^\S\t\r\n])*+[=@])'
    r"|[;|]" + _formula_start(r"[^\S\r\n]", r"[\d.,%$ \t\xa0\-]", r";|\r\n")
    + r"|\t" + _formula_start(r"[^\S\t\r\n]", r"[\d.,%$ \xa0\-]", r";\t|\r\n")
)


def spreadsheet_text(value: Any) -> str:
    """The value as text, marked when it starts as a formula does."""

    text = _text(value)
    body = text.lstrip()
    if body.startswith(("=", "+", "-", "@")) or (
        body != text and text.startswith(("\t", "\r", "\n"))
    ):
        return "'" + text
    return text


def spreadsheet_cell(value: Any) -> str:
    """The text for a CSV, also marked where another separator starts a formula."""

    text = spreadsheet_text(value)
    # Tabs and line breaks are not printable, so most cells stop here.
    if ";" in text or "|" in text or not text.isprintable():
        return _SPLIT_FORMULA.sub(
            lambda found: found[0] if found[1] else found[0] + "'", text
        )
    return text


def _marks(recording: list[dict]) -> dict[str, str]:
    """The Personal mark, the fiscal number and the 606 answer of the draft that
    recorded an activity, as the export's own words; a personal expense stays
    in the export with its mark, never dropped."""

    from argus.domain.business.contracts.facts import (
        BusinessResolution,
        fiscal_inclusion,
        fiscal_value,
        is_personal,
    )

    for draft in recording:
        typed = (draft.get("resolution") or {}).get("business")
        if not typed:
            continue
        facts = BusinessResolution.model_validate(typed).facts
        answer = fiscal_inclusion(facts)
        return {
            "personal": "yes" if is_personal(facts) else "no",
            "fiscal_value": fiscal_value(facts) or "",
            "include_606": "" if answer is None else ("yes" if answer else "no"),
        }
    return {"personal": "no", "fiscal_value": "", "include_606": ""}


def record_rows(snapshot: ExportSnapshot) -> list[dict[str, str]]:
    if len(snapshot.activities) > MAX_ROWS or len(snapshot.unresolved) > MAX_ROWS:
        raise ExportLimit("export_record_limit")
    if len(snapshot.sources) > MAX_SOURCES:
        raise ExportLimit("export_source_limit")
    rows = []
    seen = set()
    for activity in snapshot.activities:
        identifier = str(UUID(str(activity["activity_id"])))
        if identifier in seen:
            raise ValueError("duplicate_canonical_activity")
        seen.add(identifier)
        day = occurred_on(activity)
        if not snapshot.period.start <= day <= snapshot.period.end:
            continue
        linked = [s for s in snapshot.sources if UUID(identifier) in s.activity_ids]
        funding = "unknown"
        if activity.get("funding") == "owner_funds":
            funding = "owner_funds"
        elif activity.get("legs"):
            funding = "business_account"
        row = {column: _text(activity.get(column)) for column in COLUMNS}
        row.update(
            activity_id=identifier,
            activity_revision=str(activity["revision"]),
            occurred_on=day.isoformat(),
            funding=funding,
            account_ids=";".join(
                sorted(str(leg["account_id"]) for leg in activity["legs"])
            ),
            draft_ids=";".join(
                sorted(
                    {str(d) for s in linked for d in s.draft_ids}
                    | set(activity.get("draft_ids", ()))
                )
            ),
            source_ids=";".join(sorted(str(s.source_id) for s in linked)),
        )
        if any(len(value) > 32767 for value in row.values()):
            raise ExportLimit("export_cell_limit")
        rows.append(row)
    return sorted(rows, key=lambda row: (row["occurred_on"], row["activity_id"]))


def _known(fact: Any) -> str:
    return fact.value if isinstance(fact, Known) and fact.value else ""


def sheet_rows(
    rows: Sequence[Mapping[str, str]],
    records: Sequence[FiscalRecord],
    reconciliation: Sequence[Mapping[str, Any]],
    settlements: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Each recorded row as the accountant reads it: supplier and fiscal facts
    from the last accepted review, the 606 answer from its declaration, the
    DGII summary's disposition and the month-close settlement. Net amount
    comes from the same owner as review and monthly figures."""

    approved = {str(UUID(str(record.activity_id))): record for record in records}
    status = {
        str(UUID(str(item["activity_id"]))): item["disposition"]
        for item in reconciliation
    }
    sheet = []
    for row in rows:
        record = approved.get(row["activity_id"])
        facts = record.facts if record else BusinessFacts()
        declaration = record.declaration if record else None
        purchase = declaration if isinstance(declaration, PurchaseDeclaration) else None
        itbis = _known(getattr(facts.fiscal, "itbis", None))
        settlement = document_settlement(row, settlements)
        net = net_amount(facts, declaration, total=row["amount"]).amount
        sheet.append(
            {
                "Fecha": row["occurred_on"],
                "Proveedor": _known(facts.counterparty),
                "RNC": _known(getattr(facts.fiscal, "rnc", None)),
                "NCF": _known(getattr(facts.fiscal, "ecf", None))
                or _known(getattr(facts.fiscal, "ncf", None)),
                "Tipo de gasto": purchase.category or ""
                if purchase and not purchase.category_suggested
                else "",
                "Forma de pago": purchase.payment_method or "" if purchase else "",
                "Subtotal": money_text(Decimal(net)) if net is not None else "",
                "ITBIS": money_text(Decimal(itbis)) if itbis else "",
                "Total": row["amount"],
                "Moneda": row["currency"],
                "Estado": status.get(row["activity_id"], ""),
                "Pago": settlement.status if settlement else "",
                "Personal": "sí" if row["personal"] == "yes" else "no",
            }
        )
    return sheet


def personal_handoff(
    sheet: Sequence[Mapping[str, str]],
    rows: Sequence[Mapping[str, str]],
    originals: Mapping[str, str],
    records: Sequence[FiscalRecord],
) -> tuple[list[Mapping[str, str]], list[dict[str, str]]]:
    """To hand everything over in one sheet with a Personal column instead, return
    ``(list(sheet), [])`` here and add "Personal" to SHEET_COLUMNS."""

    sales = {
        str(UUID(str(record.activity_id)))
        for record in records
        if direction(record.document_type) is SALE
    }
    admitted = [
        personal_mark_admits(
            row["personal"] == "yes",
            {"yes": True, "no": False}.get(row["include_606"]),
            sale=row["activity_id"] in sales,
        )
        for row in rows
    ]
    business = [line for line, counts in zip(sheet, admitted, strict=True) if counts]
    personal = [
        {
            "Registro": row["activity_id"],
            "Fecha": row["occurred_on"],
            "Total": row["amount"],
            "Moneda": row["currency"],
            "Originales": ";".join(
                originals[source]
                for source in row["source_ids"].split(";")
                if source in originals
            ),
        }
        for row, counts in zip(rows, admitted, strict=True)
        if not counts
    ]
    return business, personal


def _csv(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(columns)
    writer.writerows(
        [spreadsheet_cell(row.get(column)) for column in columns] for row in rows
    )
    return output.getvalue().encode("utf-8-sig")


def _xlsx(
    sheet_values: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    unresolved: Sequence[Mapping[str, Any]],
    personal: Sequence[Mapping[str, Any]],
) -> bytes:
    output = io.BytesIO()
    with xlsxwriter.Workbook(
        output,
        {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False},
    ) as book:
        heading = book.add_format({"bold": True, "bg_color": "#E8F1ED"})
        for name, columns, values in (
            ("Recorded money", SHEET_COLUMNS, sheet_values),
            ("Record ids", ID_COLUMNS, rows),
            ("Unresolved drafts", UNRESOLVED_COLUMNS, unresolved),
            ("Personal", PERSONAL_COLUMNS, personal),
        ):
            sheet = book.add_worksheet(name)
            for col, label in enumerate(columns):
                sheet.write_string(0, col, label, heading)
            for index, row in enumerate(values, 1):
                for col, label in enumerate(columns):
                    value = spreadsheet_text(row.get(label))
                    if len(value) > 32767:
                        raise ExportLimit("export_cell_limit")
                    sheet.write_string(index, col, value)
            sheet.freeze_panes(1, 0)
            sheet.autofilter(0, 0, len(values), len(columns) - 1)
            sheet.set_column(0, len(columns) - 1, 22)
    return output.getvalue()


def _fits(size: int, total: int) -> bool:
    return size <= MAX_SOURCE_BYTES and total + size <= MAX_TOTAL_BYTES


def _note_bytes(source: ExportSource, total: int) -> int:
    content = source.text.encode("utf-8")
    if source.expected_sha256 and hashlib.sha256(content).hexdigest() != source.expected_sha256:
        return 0
    return len(content) if _fits(len(content), total) else 0


def build_archive(
    snapshot: ExportSnapshot,
    read_original: Callable[[ExportSource], bytes | None],
    registry: RncRegistry | None = None,
) -> bytes:
    rows = record_rows(snapshot)
    included = {UUID(row["activity_id"]) for row in rows}
    pending = {UUID(str(row["draft_id"])) for row in snapshot.unresolved}
    selected = [
        s
        for s in snapshot.sources
        if included.intersection(s.activity_ids) or pending.intersection(s.draft_ids)
    ]
    unlinked_drafts = sorted(
        str(draft) for draft in pending if not any(draft in s.draft_ids for s in selected)
    )
    if len({source.source_id for source in selected}) != len(selected):
        raise ValueError("duplicate_canonical_source")
    output = io.BytesIO()
    entries = []
    total = 0
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for source in selected:
            source_id = str(UUID(str(source.source_id)))
            entry = {
                "source_id": source_id,
                "draft_ids": [str(v) for v in source.draft_ids],
                "activity_ids": [str(v) for v in source.activity_ids],
                "kind": source.kind,
                "original_filename": source.filename,
                "media_type": source.media_type,
                "file": None,
                "sha256": None,
                "availability": "unavailable",
            }
            try:
                content = (
                    source.text.encode("utf-8")
                    if source.text is not None
                    else read_original(source)
                )
            except OriginalUnavailable as error:
                entry["availability"] = str(error)
                content = None
            except (OSError, TimeoutError):
                content = None
            if content is not None:
                digest = hashlib.sha256(content).hexdigest()
                if source.expected_sha256 and digest != source.expected_sha256:
                    entry["availability"] = "hash_mismatch"
                elif not _fits(len(content), total):
                    entry["availability"] = "size_limit"
                else:
                    extension = (
                        "txt"
                        if source.text is not None
                        else {
                            "application/pdf": "pdf",
                            "image/png": "png",
                            "image/jpeg": "jpg",
                            "text/plain": "txt",
                            "text/csv": "csv",
                            "message/rfc822": "eml",
                            "application/xml": "xml",
                            "text/xml": "xml",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
                        }.get(source.media_type, "bin")
                    )
                    path = f"originals/{source_id}.{extension}"
                    archive.writestr(path, content)
                    total += len(content)
                    entry.update(
                        file=path,
                        sha256=digest,
                        availability="included",
                        size_bytes=len(content),
                    )
            entries.append(entry)
        dgii, _lines = fiscal_manifest(
            snapshot.fiscal_records,
            rnc=snapshot.business_rnc,
            business_name=snapshot.business_name,
            start=snapshot.period.start,
            end=snapshot.period.end,
            captured_on=business_day(snapshot.captured_at),
            registry=registry,
        )
        sheet = sheet_rows(
            rows,
            snapshot.fiscal_records,
            dgii["reconciliation"],
            snapshot.settlements,
        )
        business, personal = personal_handoff(
            sheet,
            rows,
            {entry["source_id"]: entry["file"] for entry in entries if entry["file"]},
            snapshot.fiscal_records,
        )
        csv_bytes = _csv(business, SHEET_COLUMNS)
        personal_bytes = _csv(personal, PERSONAL_COLUMNS)
        xlsx_bytes = _xlsx(business, rows, snapshot.unresolved, personal)
        archive.writestr("records.csv", csv_bytes)
        archive.writestr("personal.csv", personal_bytes)
        archive.writestr("records.xlsx", xlsx_bytes)
        archive.writestr("unresolved.csv", _csv(snapshot.unresolved, UNRESOLVED_COLUMNS))
        manifest = {
            "schema_version": 1,
            "period": {
                "start": snapshot.period.start.isoformat(),
                "end": snapshot.period.end.isoformat(),
                "date_basis": "canonical occurred_at in recorded time_zone",
                "inclusive": True,
            },
            "captured_at": snapshot.captured_at.isoformat(),
            "records": rows,
            "dgii": dgii,
            "unresolved_drafts": list(snapshot.unresolved),
            "unresolved_scope": "Open or accepting drafts dated in the period, plus all undated drafts; never included as recorded money.",
            "unresolved_in_money_totals": False,
            "evidence_complete": all(e["availability"] == "included" for e in entries)
            and all(row["source_ids"] for row in rows)
            and not unlinked_drafts,
            "drafts_without_linked_sources": unlinked_drafts,
            "activities_without_linked_sources": [
                row["activity_id"] for row in rows if not row["source_ids"]
            ],
            "sources": entries,
            "files": {
                "records.csv": hashlib.sha256(csv_bytes).hexdigest(),
                "personal.csv": hashlib.sha256(personal_bytes).hexdigest(),
                "records.xlsx": hashlib.sha256(xlsx_bytes).hexdigest(),
            },
        }
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
    if len(output.getvalue()) > MAX_TOTAL_BYTES + 5 * 1024 * 1024:
        raise ExportLimit("export_archive_limit")
    return output.getvalue()


def _without_removed_activities(
    activities: Sequence[Mapping[str, Any]],
    sources: Sequence[ExportSource],
    removed_ids: set[UUID],
) -> tuple[tuple[Mapping[str, Any], ...], list[ExportSource]]:
    remaining_activities = []
    removed_drafts = set()
    for activity in activities:
        if UUID(activity["activity_id"]) in removed_ids:
            removed_drafts.update(UUID(draft_id) for draft_id in activity["draft_ids"])
        else:
            remaining_activities.append(activity)

    remaining_sources = []
    for source in sources:
        draft_ids = tuple(d for d in source.draft_ids if d not in removed_drafts)
        activity_ids = tuple(a for a in source.activity_ids if a not in removed_ids)
        if draft_ids or activity_ids:
            remaining_sources.append(
                replace(source, draft_ids=draft_ids, activity_ids=activity_ids)
            )
    return tuple(remaining_activities), remaining_sources


class _ActivityRevised(Exception):
    """A correction committed while the export was preparing originals."""


def export_package(authority, context, period: ExportPeriod, objects) -> ExportPackage:
    from argus.domain.business.authority import ActionError

    originals: dict[UUID, _Prepared] = {}
    try:
        return _export_snapshot(authority, context, period, objects, originals)
    except _ActivityRevised:
        pass

    # Re-select the period, money rows and evidence together after a correction.
    try:
        return _export_snapshot(authority, context, period, objects, originals)
    except _ActivityRevised:
        raise ActionError("stale_version", "stale_version") from None


_ORIGINAL_COLUMNS = (
    "d.draft->>'sha256' as original_sha256,"
    "d.draft->>'media_type' as original_media_type,"
    "d.source_sha256,d.source_path,d.rebuilt_path,d.rebuilt_media_type,d.rebuilt_sha256,"
    "d.source_size_bytes,d.rebuilt_size_bytes,"
    "octet_length(d.source_bytes) as legacy_size,"
    "case when d.source_path is null then encode(sha256(d.source_bytes),'hex') end as legacy_sha256"
)


def _original_rows(
    cursor: Cursor[dict],
    context: ActionContext,
    sources: Sequence[ExportSource],
    *,
    locked: bool = False,
) -> dict[UUID, dict[str, Any]]:
    identifiers = [source.source_id for source in sources if source.text is None]
    if not identifiers:
        return {}
    cursor.execute(
        f"select s.id,{_ORIGINAL_COLUMNS},c.id as live_connection"
        " from public.financial_document_extractions d"
        " join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
        " join public.business_sources s on s.connection_id=c.id and s.space_id=c.owner_space_id"
        " where s.id=any(%s::uuid[]) and s.space_id=%s and c.user_id=%s"
        " and c.status <> 'disconnected' and c.source='statement'"
        + (" for share of c,d" if locked else ""),
        (identifiers, context.actor.space_id, context.owner_id),
    )
    return {row["id"]: row for row in cursor.fetchall()}


@dataclass(frozen=True)
class _Pointer:
    path: str | None
    digest: str | None
    size: int | None = field(compare=False)
    media_type: str | None
    legacy_sha256: str | None = None


def _pointer(
    source: ExportSource, row: Mapping[str, Any] | None, owner: str
) -> _Pointer | None:
    from argus.domain.ingestion.documents.objects import IMAGE_MEDIA_TYPES

    if row is None or row["live_connection"] != source.connection_id:
        return None
    if row["original_sha256"] != source.original_sha256 or row["source_sha256"] not in (
        None,
        source.original_sha256,
    ):
        raise OriginalUnavailable("source_changed")
    image = row["original_media_type"] in IMAGE_MEDIA_TYPES
    if image:
        path = row["rebuilt_path"]
        if path is None:
            return None
        size = row["rebuilt_size_bytes"]
        allowed = {f"rebuilt/{owner}/{source.original_sha256}"}
        digest, media = row["rebuilt_sha256"], row["rebuilt_media_type"]
    else:
        path = row["source_path"]
        sizes = [
            n for n in (row["source_size_bytes"], row["legacy_size"]) if n is not None
        ]
        size = max(sizes) if sizes else None
        allowed = {
            f"sealed/{owner}/{source.original_sha256}",
            f"{owner}/{source.connection_id}/{source.original_sha256}",
        }
        digest, media = source.original_sha256, source.media_type
    if (size or 0) > MAX_SOURCE_BYTES:
        raise OriginalUnavailable("size_limit")
    if path is not None and path not in allowed:
        raise OriginalUnavailable("path_mismatch")
    return _Pointer(
        path, digest, size, media, row["legacy_sha256"] if path is None else None
    )


@dataclass(frozen=True)
class _Prepared:
    pointer: _Pointer | None = None
    content: bytes | None = None
    reason: str | None = None
    deferred_size: int | None = None


class _Originals:
    """Keep only fitting, verified original bytes until the owner snapshot."""

    def __init__(
        self,
        authority: BusinessAuthority,
        context: ActionContext,
        store: PostgresDocumentStore,
        objects: SourceObjects,
        rows: dict[UUID, dict[str, Any] | None],
        prepared: dict[UUID, _Prepared],
    ) -> None:
        self.authority, self.context = authority, context
        self.store, self.objects, self.rows = store, objects, rows
        self.prepared = prepared

    def reuse(self, sources: Sequence[ExportSource]) -> None:
        if not self.prepared:
            return
        selected = {source.source_id: source for source in sources if source.text is None}
        for identifier in tuple(self.prepared):
            item = self.prepared[identifier]
            source = selected.get(identifier)
            try:
                live = (
                    _pointer(source, self.rows.get(identifier), self.context.owner_id)
                    if source is not None else None
                )
            except OriginalUnavailable:
                live = None
            if live is None or live != item.pointer or item.content is None:
                del self.prepared[identifier]

    def _rebuilt(self, source: ExportSource) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        from argus.domain.business.authority import authorize
        from argus.domain.ingestion.documents.models import DocumentExtractionError
        from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
        from argus.domain.ingestion.documents.rebuilt import ensure_rebuilt_image

        # Image production can write a copy. Recheck its permission first.
        with self.authority.pool.connection() as db, db.transaction():
            authorize(db, self.context.actor, self.context.grant_id).require("export")
            with db.cursor(row_factory=dict_row) as cursor:
                live = _original_rows(cursor, self.context, [source]).get(
                    source.source_id
                )
        if live is None or live["live_connection"] != source.connection_id:
            return None
        if live["original_sha256"] != source.original_sha256:
            raise OriginalUnavailable("source_changed")
        try:
            ensure_rebuilt_image(
                store=self.store,
                user_id=self.context.owner_id,
                connection_id=str(source.connection_id),
            )
        except (SourceStorageUnavailable, DocumentExtractionError):
            return None
        with self.authority.pool.connection() as db, db.transaction():
            with db.cursor(row_factory=dict_row) as cursor:
                return _original_rows(cursor, self.context, [source]).get(
                    source.source_id
                )

    def _bytes(self, source: ExportSource, pointer: _Pointer) -> bytes | None:
        from loguru import logger

        from argus.domain.ingestion.documents.objects import verify_content

        if pointer.path is not None:
            return verify_content(self.objects.get(pointer.path), pointer.digest or "")
        with self.authority.pool.connection() as db:
            stored = db.execute(
                "select source_bytes from public.financial_document_extractions"
                " where user_id=%s and connection_id=%s and source_path is null"
                " and octet_length(source_bytes)<=%s",
                (self.context.owner_id, source.connection_id, MAX_SOURCE_BYTES),
            ).fetchone()
        logger.info("document_original_read caller=export_inline_reader")
        return verify_content(
            bytes(stored[0]) if stored and stored[0] is not None else None,
            pointer.digest or "",
        )

    def _fetch(self, source: ExportSource, total: int) -> _Prepared:
        from argus.domain.ingestion.documents.objects import (
            IMAGE_MEDIA_TYPES,
            SourceStorageUnavailable,
        )

        owner = self.context.owner_id
        row = self.rows.get(source.source_id)
        pointer = None
        try:
            pointer = _pointer(source, row, owner)
            if (
                row is not None
                and row["live_connection"] == source.connection_id
                and row["original_media_type"] in IMAGE_MEDIA_TYPES
            ):
                if pointer is None:
                    # A missing rebuilt copy can be produced lazily.
                    row = self.rows[source.source_id] = self._rebuilt(source)
                    pointer = _pointer(source, row, owner)
            if pointer is None:
                return _Prepared()
            if pointer.size is not None and not _fits(pointer.size, total):
                return _Prepared(pointer, deferred_size=pointer.size)
            content = self._bytes(source, pointer)
            if content is None and row["original_media_type"] in IMAGE_MEDIA_TYPES:
                # A recorded copy can be missing from storage.
                row = self.rows[source.source_id] = self._rebuilt(source)
                pointer = _pointer(source, row, owner)
                if pointer is None:
                    return _Prepared()
                if pointer.size is not None and not _fits(pointer.size, total):
                    return _Prepared(pointer, deferred_size=pointer.size)
                content = self._bytes(source, pointer)
            if content is not None and not _fits(len(content), total):
                if len(content) > MAX_SOURCE_BYTES:
                    return _Prepared(pointer, reason="size_limit")
                return _Prepared(pointer, deferred_size=len(content))
            return _Prepared(pointer, content)
        except OriginalUnavailable as error:
            return _Prepared(pointer, reason=str(error))
        except (SourceStorageUnavailable, OSError, TimeoutError):
            return _Prepared(pointer)

    def download(self, sources: Sequence[ExportSource]) -> list[ExportSource]:
        total = 0
        downloads = []
        for source in sources:
            if source.text is not None:
                total += _note_bytes(source, total)
            else:
                old = self.prepared.get(source.source_id)
                if old is None or (
                    old.deferred_size is not None and _fits(old.deferred_size, total)
                ):
                    old = self.prepared[source.source_id] = self._fetch(source, total)
                if old.pointer is not None and (
                    old.content is not None or old.deferred_size is not None
                ):
                    source = replace(
                        source,
                        media_type=old.pointer.media_type,
                        expected_sha256=old.pointer.digest,
                    )
                if old.content is not None:
                    size = len(old.content)
                    if _fits(size, total):
                        total += size
                    else:
                        self.prepared[source.source_id] = replace(
                            old, content=None, deferred_size=size
                        )
            downloads.append(source)
        return downloads

    def recheck(
        self, sources: Sequence[ExportSource], rows: Mapping[UUID, dict[str, Any]]
    ) -> None:
        wanted = {source.source_id for source in sources}
        for key in self.prepared.keys() - wanted:
            del self.prepared[key]
        for source in sources:
            if source.text is not None:
                continue
            previous = self.prepared[source.source_id]
            try:
                live = _pointer(source, rows.get(source.source_id), self.context.owner_id)
                if live is None:
                    self.prepared[source.source_id] = _Prepared()
                elif live.media_type != source.media_type or (
                    previous.pointer is not None and live != previous.pointer
                ):
                    self.prepared[source.source_id] = _Prepared(reason="source_changed")
            except OriginalUnavailable as error:
                self.prepared[source.source_id] = _Prepared(reason=str(error))

    def can_refill(self, sources: Sequence[ExportSource]) -> bool:
        total = 0
        for source in sources:
            if source.text is not None:
                total += _note_bytes(source, total)
            else:
                item = self.prepared[source.source_id]
                if item.content is not None:
                    total += len(item.content)
                elif item.deferred_size is not None and _fits(item.deferred_size, total):
                    return True
        return False

    def read(self, source: ExportSource) -> bytes | None:
        item = self.prepared[source.source_id]
        if item.reason is not None or item.deferred_size is not None:
            raise OriginalUnavailable(item.reason or "size_limit")
        return item.content


def _fiscal_registry(cursor: Cursor[dict], snapshot: ExportSnapshot) -> RncRegistry:
    from argus.domain.business.dgii_export import fiscal_form
    from argus.domain.business.dgii_line import confirmed_declaration
    from argus.domain.business.dgii_validation import fact_value
    from argus.domain.business.fiscal_identity import identity_digits

    return registry_snapshot(
        cursor,
        {
            digits
            for record in snapshot.fiscal_records
            if snapshot.period.start <= record.occurred_on <= snapshot.period.end
            if (form := fiscal_form(record)) is not None
            if personal_mark_admits(
                record.personal, record.include_606, sale=form == "607"
            )
            if confirmed_declaration(record) is not None
            if (digits := identity_digits(fact_value(record, "rnc")))
        },
    )


def _export_snapshot(
    authority, context, period: ExportPeriod, objects, prepared_bytes: dict[UUID, _Prepared]
) -> ExportPackage:
    from psycopg.rows import dict_row

    from argus.domain.business.authority import ActionError, authorize
    from argus.domain.business.dgii_snapshot import fiscal_snapshot
    from argus.domain.business.month_close_store import read_settlements
    from argus.domain.business.transactions import lock_owner
    from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
    from argus.domain.recording.canonical_groups import VisibleAccounts, load
    from argus.domain.recording.money_reads import current_activities
    from argus.domain.recording.postgres_repository import (
        PostgresFinancialAccountRepository,
    )

    with authority.pool.connection() as connection, connection.transaction():
        connection.execute("set transaction isolation level repeatable read")
        auth = authorize(connection, context.actor, context.grant_id)
        auth.require("export")
        if auth.context.owner_id != context.owner_id:
            raise ActionError("not_found", "business_record_not_found")
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "select count(*) as count from public.financial_record_revisions v"
                " join public.financial_records r on r.id=v.record_id and r.user_id=v.user_id"
                " left join public.financial_accounts a on a.id=r.account_id and a.user_id=r.user_id"
                " where r.user_id=%s and (a.owner_space_id=%s or r.owner_space_id=%s)",
                (context.owner_id, context.actor.space_id, context.actor.space_id),
            )
            if cursor.fetchone()["count"] > MAX_ROWS * 10:
                raise ExportLimit("export_history_limit")
            canonical = load(
                PostgresFinancialAccountRepository(authority.pool),
                connection,
                {context.owner_id},
                scope=context.scope,
            )
            activities = tuple(
                current_activities(
                    VisibleAccounts(
                        [
                            stored
                            for stored in canonical.records
                            if stored.account.user_id == context.owner_id
                        ],
                        canonical,
                    )
                )
            )
            if len(activities) > MAX_ROWS:
                raise ExportLimit("export_record_limit")
            visible = (
                " and not exists (select 1 from public.business_receipt_documents f"
                " where f.parent_draft_id=e.id and f.space_id=e.owner_space_id)"
                if business_receipt_documents_enabled() else ""
            )
            cursor.execute(
                "select id,version,state,activity_id,resolution from public.financial_import_events e"
                f" where user_id=%s and owner_space_id=%s and {listed_event('e')}"
                + visible + " order by created_at,id limit %s",
                (context.owner_id, context.actor.space_id, MAX_ROWS + 1),
            )
            drafts = cursor.fetchall()
            if len(drafts) > MAX_ROWS:
                raise ExportLimit("export_draft_limit")
            chosen = select_window(activities, drafts, period)
            unresolved, selected_drafts = chosen.unresolved, chosen.draft_ids
            cursor.execute(
                "select s.id,s.kind,s.text_content,s.connection_id,d.draft,"
                " array_agg(distinct l.draft_id) as draft_ids,"
                " array_remove(array_agg(distinct e.activity_id),null) as activity_ids,"
                f" {_ORIGINAL_COLUMNS},c.id as live_connection"
                " from public.business_sources s join public.business_draft_sources l"
                " on l.source_id=s.id and l.space_id=s.space_id"
                " join public.financial_import_events e on e.id=l.draft_id and e.owner_space_id=l.space_id"
                " left join public.financial_document_extractions d on d.connection_id=s.connection_id and d.user_id=e.user_id"
                " left join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
                " and c.owner_space_id=s.space_id and c.status<>'disconnected' and c.source='statement'"
                " where s.space_id=%s and e.user_id=%s and l.draft_id=any(%s::uuid[])"
                " group by s.id,d.connection_id,c.id order by s.id limit %s",
                (
                    context.actor.space_id,
                    context.owner_id,
                    list(selected_drafts),
                    MAX_SOURCES + 1,
                ),
            )
            source_rows = cursor.fetchall()
            if len(source_rows) > MAX_SOURCES:
                raise ExportLimit("export_source_limit")
            sources = tuple(
                ExportSource(
                    source_id=row["id"],
                    draft_ids=tuple(row["draft_ids"]),
                    activity_ids=tuple(row["activity_ids"]),
                    kind=row["kind"],
                    filename=(row["draft"] or {}).get("filename"),
                    media_type=(row["draft"] or {}).get("media_type"),
                    text=row["text_content"],
                    connection_id=row["connection_id"],
                    expected_sha256=row["source_sha256"]
                    or (row["draft"] or {}).get("sha256"),
                    original_sha256=row["source_sha256"]
                    or (row["draft"] or {}).get("sha256"),
                )
                for row in source_rows
            )
            originals = {row["id"]: row for row in source_rows if row["live_connection"] is not None}
            activities = tuple(
                dict(
                    a,
                    draft_ids=[
                        str(d["id"])
                        for d in drafts
                        if str(d["activity_id"]) == a["activity_id"]
                    ],
                    **_marks(
                        [d for d in drafts if str(d["activity_id"]) == a["activity_id"]]
                    ),
                )
                for a in activities
            )

    store = PostgresDocumentStore(authority.pool, objects)
    pending = {UUID(str(row["draft_id"])) for row in unresolved}
    selected = [
        source for source in sources
        if chosen.activity_ids.intersection(source.activity_ids)
        or pending.intersection(source.draft_ids)
    ]
    prepared = _Originals(authority, context, store, objects, originals, prepared_bytes)
    prepared.reuse(selected)

    while True:
        downloads = prepared.download(selected)

        # Read committed sees corrections that landed during source preparation.
        with authority.pool.connection() as connection, connection.transaction():
            lock_owner(connection, context.owner_id)
            current = authorize(connection, context.actor, context.grant_id)
            current.require("export")
            if current.context.owner_id != context.owner_id:
                raise ActionError("not_found", "business_record_not_found")
            with connection.cursor(row_factory=dict_row) as cursor:
                # The scoped canonical read selected these globally unique group IDs.
                versions = {UUID(a["activity_id"]): a["revision"] for a in activities}
                activity_ids = versions.keys()
                removed_ids = set()
                if activity_ids:
                    cursor.execute(
                        "select id,current_revision from public.financial_activity_groups"
                        " where id=any(%s::uuid[]) and reversed_at is null",
                        (list(activity_ids),),
                    )
                    live = cursor.fetchall()
                    if any(row["current_revision"] != versions[row["id"]] for row in live):
                        raise _ActivityRevised
                    removed_ids = activity_ids - {row["id"] for row in live}
                edited_drafts = {
                    d["id"]: d["resolution"]
                    for d in drafts if d["state"] == "accepted"
                }
                if edited_drafts:
                    cursor.execute(
                        "select id, resolution"
                        " from public.financial_import_events where owner_space_id=%s"
                        " and id=any(%s::uuid[]) and state='accepted'",
                        (context.actor.space_id, list(edited_drafts)),
                    )
                    for row in cursor.fetchall():
                        previous = edited_drafts[row["id"]]
                        live_resolution = row["resolution"]
                        if live_resolution.get("accepted_edit_version") != previous.get(
                            "accepted_edit_version"
                        ) or (
                            live_resolution != previous
                            and _marks([row]) != _marks([{"resolution": previous}])
                        ):
                            raise _ActivityRevised
                if removed_ids:
                    activities, downloads = _without_removed_activities(
                        activities, downloads, removed_ids
                    )

                fiscal_records, business_rnc, business_name = fiscal_snapshot(
                    cursor, context, activities
                )
                snapshot = ExportSnapshot(
                    period,
                    activities,
                    tuple(downloads),
                    tuple(unresolved),
                    utcnow(),
                    fiscal_records,
                    business_rnc,
                    business_name,
                    settlements=read_settlements(
                        cursor, context.owner_id, str(context.actor.space_id)
                    ),
                )
                live_sources = _original_rows(cursor, context, downloads, locked=True)
                authorize(connection, context.actor, context.grant_id).require("export")
                prepared.recheck(downloads, live_sources)
                registry = _fiscal_registry(cursor, snapshot)

        # Removed or changed evidence can make room for a previously skipped
        # source. Each refill either settles a new source or finishes.
        selected = downloads
        if not prepared.can_refill(downloads):
            break

    content = build_archive(snapshot, prepared.read, registry)
    with authority.pool.connection() as connection, connection.transaction():
        current = authorize(connection, context.actor, context.grant_id)
        current.require("export")
        if current.context.owner_id != context.owner_id:
            raise ActionError("not_found", "business_record_not_found")
    return ExportPackage(
        content,
        snapshot.business_name,
        snapshot.business_rnc,
        snapshot.captured_at,
    )
