import csv
import hashlib
import io
import json
from datetime import date, datetime, timezone
from urllib.parse import unquote
from uuid import UUID
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from argus.domain.business import export
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.reporting_file import package_filename

from tests.dgii.test_packet import practice_records

ACTIVITY = UUID(int=1)
DRAFT = UUID(int=2)
SOURCE = UUID(int=3)
ACCOUNT = UUID(int=4)
NOW = datetime(2026, 10, 11, 12, tzinfo=timezone.utc)


def activity(**updates):
    return {
        "activity_id": str(ACTIVITY),
        "revision": 1,
        "kind": "expense",
        "occurred_at": NOW,
        "time_zone": "America/Santo_Domingo",
        "recorded_at": NOW,
        "amount": "850.00",
        "amount_minor": 85000,
        "currency": "DOP",
        "funding": "owner_funds",
        "legs": [],
        "note": "SYNTHETIC — compra de prueba",
        "category_id": None,
        **updates,
    }


def snapshot(**updates):
    return export.ExportSnapshot(
        **{
            "period": export.ExportPeriod(date(2026, 10, 1), date(2026, 10, 31)),
            "activities": (activity(),),
            "sources": (
                export.ExportSource(
                    SOURCE,
                    (DRAFT,),
                    (ACTIVITY,),
                    "message",
                    text="  Original synthetic note\n",
                ),
            ),
            "unresolved": (),
            "captured_at": NOW,
            **updates,
        }
    )


def unpack(value):
    with ZipFile(io.BytesIO(value)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def sheet_rows(content, sheet=1):
    files = unpack(content)
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    strings = [
        "".join(node.itertext())
        for node in ElementTree.fromstring(files["xl/sharedStrings.xml"]).findall(
            "m:si", ns
        )
    ]
    root = ElementTree.fromstring(files[f"xl/worksheets/sheet{sheet}.xml"])
    assert not root.findall(".//m:f", ns)
    assert not root.findall(".//m:hyperlink", ns)
    return [
        [strings[int(cell.find("m:v", ns).text)] for cell in row]
        for row in root.findall("m:sheetData/m:row", ns)
    ]


def test_csv_xlsx_and_manifest_share_canonical_money():
    files = unpack(export.build_archive(snapshot(), lambda _: None))
    rows = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    assert sheet_rows(files["records.xlsx"]) == rows
    manifest = json.loads(files["manifest.json"])
    assert manifest["records"][0]["amount_minor"] == "85000"
    assert manifest["records"][0]["funding"] == "owner_funds"
    assert manifest["records"][0]["account_ids"] == ""
    assert manifest["records"][0]["draft_ids"] == str(DRAFT)
    original = files[manifest["sources"][0]["file"]]
    assert original == b"  Original synthetic note\n"
    assert manifest["sources"][0]["sha256"] == hashlib.sha256(original).hexdigest()
    assert (
        manifest["files"]["records.xlsx"]
        == hashlib.sha256(files["records.xlsx"]).hexdigest()
    )


def test_a_month_with_a_prepared_606_hands_over_records_and_originals_only():
    september = datetime(2026, 9, 10, 12, tzinfo=timezone.utc)
    archive = export.build_archive(
        snapshot(
            period=export.ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
            activities=(activity(occurred_at=september, recorded_at=september),),
            captured_at=datetime(2026, 10, 18, 12, tzinfo=timezone.utc),
            fiscal_records=practice_records(),
            business_rnc="199990013",
            business_name="Taller Ensayo",
        ),
        lambda _: None,
    )
    files = unpack(archive)
    assert set(files) == {
        f"originals/{SOURCE}.txt",
        "records.csv",
        "personal.csv",
        "records.xlsx",
        "unresolved.csv",
        "manifest.json",
    }
    manifest = json.loads(files["manifest.json"])
    assert set(manifest["files"]) == {"records.csv", "personal.csv", "records.xlsx"}
    assert manifest["dgii"]["forms"]["606"]["status"] == "prepared_candidate"
    assert manifest["dgii"]["forms"]["606"]["record_count"] == 3


@pytest.mark.parametrize(
    "note",
    [
        "=SUM(1,2)",
        "+1",
        "-1",
        "@SUM(1)",
        " \t=1",
        "\nhttp://evil.test",
        "https://example.test",
    ],
)
def test_untrusted_cells_never_become_formulas_or_hyperlinks(note):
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
            counterparty=Known(value=note, origin="extracted", source_ids=(SOURCE,))
        ),
        declaration=None,
        source_ids=(),
    )
    files = unpack(
        export.build_archive(
            snapshot(activities=(activity(note=note),), fiscal_records=(supplier,)),
            lambda _: None,
        )
    )
    rows = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    assert rows == sheet_rows(files["records.xlsx"])
    exported = rows[1][rows[0].index("Proveedor")]
    assert exported == (note if note.startswith("https:") else "'" + note)
    assert "note" not in sheet_rows(files["records.xlsx"], 2)[0]
    assert json.loads(files["manifest.json"])["records"][0]["note"] == note


def test_sheet_ends_with_the_settlement_and_unresolved_drafts_carry_none():
    paid = activity()
    pending = activity(activity_id=str(UUID(int=5)))
    transfer = activity(activity_id=str(UUID(int=6)), kind="transfer")
    settlements = {
        str(ACTIVITY): {
            "status": "pagado",
            "settled_on": date(2026, 10, 11),
            "payment_method": "transferencia",
        }
    }
    unresolved = (
        {
            "draft_id": str(DRAFT),
            "version": 1,
            "review_state": "open",
            "occurred_on": "2026-10-12",
            "reason": "not_recorded",
        },
    )
    files = unpack(
        export.build_archive(
            snapshot(
                activities=(paid, pending, transfer),
                settlements=settlements,
                unresolved=unresolved,
            ),
            lambda _: None,
        )
    )
    rows = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    assert rows[0] == list(export.SHEET_COLUMNS)
    assert rows[0][-2:] == ["Estado", "Pago"]
    assert [row[-1] for row in rows[1:]] == ["pagado", "pendiente", ""]
    assert sheet_rows(files["records.xlsx"]) == rows
    drafts = list(csv.reader(io.StringIO(files["unresolved.csv"].decode("utf-8-sig"))))
    assert drafts[0] == list(export.UNRESOLVED_COLUMNS)
    assert drafts[1][drafts[0].index("review_state")] == "open"
    assert "Pago" not in sheet_rows(files["records.xlsx"], 2)[0]
    assert "Pago" not in sheet_rows(files["records.xlsx"], 3)[0]


def test_canonical_kind_currency_and_receiving_account_remain_explicit():
    income = activity(
        activity_id=str(UUID(int=9)),
        kind="income",
        currency="USD",
        amount="7.12",
        amount_minor=712,
        funding=None,
        legs=[{"account_id": str(ACCOUNT)}],
    )
    rows = export.record_rows(snapshot(activities=(activity(), income)))
    assert {(r["kind"], r["currency"], r["funding"], r["amount"]) for r in rows} == {
        ("expense", "DOP", "owner_funds", "850.00"),
        ("income", "USD", "business_account", "7.12"),
    }


def test_dates_use_canonical_timezone_and_do_not_invent_missing_dates():
    item = activity(occurred_at=datetime(2026, 10, 1, 1, tzinfo=timezone.utc))
    assert export.record_rows(snapshot(activities=(item,))) == []
    with pytest.raises((TypeError, AttributeError)):
        export.record_rows(snapshot(activities=(activity(occurred_at=None),)))


def test_undated_drafts_are_separate_from_money():
    unresolved = (
        {
            "draft_id": str(DRAFT),
            "version": 1,
            "review_state": "open",
            "occurred_on": None,
            "reason": "date_unknown",
        },
    )
    files = unpack(
        export.build_archive(
            snapshot(activities=(), unresolved=unresolved), lambda _: None
        )
    )
    manifest = json.loads(files["manifest.json"])
    assert manifest["records"] == []
    assert manifest["unresolved_drafts"] == list(unresolved)
    assert manifest["unresolved_in_money_totals"] is False
    assert len(sheet_rows(files["records.xlsx"], 3)) == 2
    assert b"Original synthetic note" in files[f"originals/{SOURCE}.txt"]


def test_attachment_bytes_path_and_individual_failure():
    content = b"%PDF-1.7\x00\xff synthetic bytes"
    sources = tuple(
        export.ExportSource(
            UUID(int=i),
            (DRAFT,),
            (ACTIVITY,),
            "attachment",
            filename="../../secret.pdf",
            media_type="application/pdf",
        )
        for i in (10, 11, 12)
    )

    def read(source):
        if source.source_id.int == 11:
            raise OSError("synthetic unavailable")
        return content if source.source_id.int == 10 else None

    files = unpack(export.build_archive(snapshot(sources=sources), read))
    manifest = json.loads(files["manifest.json"])
    assert [s["availability"] for s in manifest["sources"]] == [
        "included",
        "unavailable",
        "unavailable",
    ]
    assert not manifest["evidence_complete"]
    assert all(".." not in path for path in files)
    assert files[manifest["sources"][0]["file"]] == content
    assert manifest["sources"][0]["original_filename"] == "../../secret.pdf"


def test_hash_mismatch_and_size_limits_are_not_complete_evidence(monkeypatch):
    source = export.ExportSource(
        SOURCE, (DRAFT,), (ACTIVITY,), "attachment", expected_sha256="0" * 64
    )
    files = unpack(
        export.build_archive(snapshot(sources=(source,)), lambda _: b"altered")
    )
    assert (
        json.loads(files["manifest.json"])["sources"][0]["availability"]
        == "hash_mismatch"
    )
    monkeypatch.setattr(export, "MAX_SOURCE_BYTES", 1)
    files = unpack(export.build_archive(snapshot(), lambda _: None))
    assert (
        json.loads(files["manifest.json"])["sources"][0]["availability"] == "size_limit"
    )


def test_unknown_funding_stays_unknown_and_exact_large_amount_is_text():
    item = activity(
        funding=None, amount_minor=9007199254740993, amount="90071992547409.93"
    )
    files = unpack(export.build_archive(snapshot(activities=(item,)), lambda _: None))
    rows = sheet_rows(files["records.xlsx"], 2)
    assert rows[1][rows[0].index("amount_minor")] == "9007199254740993"
    assert rows[1][rows[0].index("funding")] == "unknown"


def test_range_rows_sources_and_cell_limits_fail_explicitly(monkeypatch):
    with pytest.raises(ValueError):
        export.ExportPeriod(date(2025, 1, 1), date(2026, 10, 1))
    with pytest.raises(ValueError):
        export.ExportPeriod(date(2026, 10, 2), date(2026, 10, 1))
    with pytest.raises(export.ExportLimit):
        export.record_rows(snapshot(activities=(activity(note="x" * 32768),)))
    with pytest.raises(ValueError, match="duplicate_canonical_activity"):
        export.record_rows(snapshot(activities=(activity(), activity())))
    monkeypatch.setattr(export, "MAX_ROWS", 0)
    with pytest.raises(export.ExportLimit):
        export.record_rows(snapshot())


def test_outside_period_originals_are_not_loaded():
    seen = []
    excluded = activity(occurred_at=datetime(2025, 1, 1, tzinfo=timezone.utc))
    files = unpack(
        export.build_archive(
            snapshot(activities=(excluded,)), lambda source: seen.append(source)
        )
    )
    assert seen == []
    assert json.loads(files["manifest.json"])["sources"] == []


def test_missing_source_links_are_explicit_not_complete_evidence():
    pending = {
        "draft_id": str(DRAFT),
        "version": 1,
        "review_state": "open",
        "occurred_on": None,
        "reason": "draft_not_prepared",
    }
    files = unpack(
        export.build_archive(snapshot(sources=(), unresolved=(pending,)), lambda _: None)
    )
    manifest = json.loads(files["manifest.json"])
    assert not manifest["evidence_complete"]
    assert manifest["activities_without_linked_sources"] == [str(ACTIVITY)]
    assert manifest["drafts_without_linked_sources"] == [str(DRAFT)]


def test_individual_total_byte_budget_preserves_successful_siblings(monkeypatch):
    sources = tuple(
        export.ExportSource(UUID(int=i), (DRAFT,), (ACTIVITY,), "message", text="abc")
        for i in (10, 11)
    )
    monkeypatch.setattr(export, "MAX_TOTAL_BYTES", 4)
    files = unpack(export.build_archive(snapshot(sources=sources), lambda _: None))
    manifest = json.loads(files["manifest.json"])
    assert [s["availability"] for s in manifest["sources"]] == ["included", "size_limit"]
    assert files[manifest["sources"][0]["file"]] == b"abc"
    assert manifest["sources"][1]["file"] is None


@pytest.fixture
def export_client(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.business_drafts import DraftContext, require_drafts
    from argus.api.documents import require_saved_documents
    from argus.api.routers import business_export
    from argus.domain.business.roles import ROLE_PERMISSIONS, BusinessRole
    from argus.domain.business.spaces import Space
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    calls = []
    actor_id, space_id = uuid4(), uuid4()
    resolved = SimpleNamespace(
        actor=SimpleNamespace(actor_id=actor_id, space_id=space_id),
        permissions=ROLE_PERMISSIONS[BusinessRole.OWNER],
    )

    class Service:
        authority = object()

        def resolve_actor(self, actor, **_pin):
            calls.append(("owner", actor))
            return resolved

        def context_for_draft(self, actor, draft, **_pin):
            calls.append(("draft", actor, draft))
            resolved.permissions = ROLE_PERMISSIONS[BusinessRole.EDITOR]
            return resolved

    class Spaces:
        value = Space(str(space_id), "Synthetic Business", str(actor_id))

        def get(self, space):
            return self.value if self.value and self.value.id == space else None

        def open_space(self, person):
            calls.append(("space", person))
            return self.value

    service, spaces = Service(), Spaces()
    app = FastAPI()

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "export-test"
        return await call_next(request)

    app.include_router(business_export.router)
    app.dependency_overrides[require_drafts] = lambda: DraftContext(service, actor_id)
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        str(actor_id), spaces
    )
    app.dependency_overrides[require_saved_documents] = lambda: SimpleNamespace(
        store=SimpleNamespace(objects=object())
    )

    def package(authority, context, period, objects):
        assert authority is service.authority and context is resolved
        calls.append(("export", period))
        return export.ExportPackage(build_fixture_zip, "", "132764196", NOW)

    build_fixture_zip = export.build_archive(snapshot(), lambda _: None)
    monkeypatch.setattr(business_export, "export_package", package)
    with TestClient(app) as client:
        yield client, calls, service, spaces, actor_id, build_fixture_zip


@pytest.mark.parametrize(
    ("language", "filename"),
    [
        ("es-419", "Mi negocio - 132764196 - 2026-10 - 2026-10-11 0800.zip"),
        ("en", "My business - 132764196 - 2026-10 - 2026-10-11 0800.zip"),
    ],
)
def test_export_api_owner_snapshot_and_safe_binary_headers(
    export_client, language, filename
):
    client, calls, _, _, actor, content = export_client
    response = client.get(
        "/business/exports?start=2026-10-01&end=2026-10-31",
        headers={"Accept-Language": language},
    )
    assert response.status_code == 200 and response.content == content
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-content-type-options"] == "nosniff"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith(f'attachment; filename="{filename}";')
    assert unquote(disposition.split("filename*=UTF-8''", 1)[1]) == filename
    assert calls[0] == ("space", str(actor))
    assert calls[1][1].actor_id == actor


def test_export_api_accountant_anchor_never_reads_own_space(export_client):
    client, calls, _, spaces, actor, _ = export_client
    spaces.value = None
    response = client.get(
        f"/business/exports?start=2026-10-01&end=2026-10-31&draft_id={DRAFT}"
    )
    assert response.status_code == 200
    assert calls[0] == ("draft", actor, DRAFT)
    assert not any(call[0] == "space" for call in calls)


def test_export_api_foreign_anchor_never_falls_back(export_client):
    from argus.domain.business.authority import ActionError

    client, calls, service, _, _, _ = export_client

    def refuse(*_, **__):
        raise ActionError("not_found", "business_record_not_found")

    service.context_for_draft = refuse
    response = client.get(
        f"/business/exports?start=2026-10-01&end=2026-10-31&draft_id={DRAFT}"
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "business_record_not_found"
    assert response.headers["cache-control"] == "no-store"
    assert not calls


def test_export_api_missing_own_space_does_not_create_one(export_client):
    client, calls, _, spaces, _, _ = export_client
    spaces.value = None
    response = client.get("/business/exports?start=2026-10-01&end=2026-10-31")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "business_space_missing"
    assert response.headers["cache-control"] == "no-store"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "query",
    [
        "",
        "start=2026-10-01",
        "start=2026-10-01&end=2026-09-30",
        "start=2025-01-01&end=2026-01-02",
        "start=0&end=2026-10-01",
        "start=20261001&end=2026-10-01",
        "start=2026-02-30&end=2026-10-01",
        "start=2026-10-01&end=2026-10-31&draft_id=bad",
        "start=2026-10-01&end=2026-10-31&space_id=bad",
        "start=2026-10-01&start=2026-10-02&end=2026-10-31",
    ],
)
def test_export_api_rejects_invalid_dates_and_authority_parameters(export_client, query):
    client, calls, _, _, _, _ = export_client
    response = client.get("/business/exports?" + query)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert not calls


@pytest.mark.parametrize("end", ["2026-01-01", "2027-01-01"])
def test_export_api_inclusive_one_and_366_day_bounds(export_client, end):
    client, _, _, _, _, _ = export_client
    assert client.get(f"/business/exports?start=2026-01-01&end={end}").status_code == 200


@pytest.mark.parametrize(
    "error,status,code",
    [
        (export.ExportLimit("export_archive_limit"), 413, "export_archive_limit"),
        (export.ExportLimit("export_history_limit"), 413, "export_history_limit"),
    ],
)
def test_export_api_limit_failure_is_problem_not_partial_zip(
    export_client, monkeypatch, error, status, code
):
    from argus.api.routers import business_export

    client, _, _, _, _, _ = export_client

    def refuse(*_, **__):
        raise error

    monkeypatch.setattr(business_export, "export_package", refuse)
    response = client.get("/business/exports?start=2026-10-01&end=2026-10-31")
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert not response.content.startswith(b"PK")


def test_export_api_final_authorization_or_database_failure_emits_no_archive(
    export_client, monkeypatch
):
    from argus.api.routers import business_export
    from argus.domain.business.authority import ActionError
    from psycopg import OperationalError

    client, _, _, _, _, _ = export_client
    for error, status in [
        (ActionError("not_found", "business_record_not_found"), 404),
        (OperationalError("synthetic DB loss"), 503),
    ]:

        def refuse(*_, failure=error, **__):
            raise failure

        monkeypatch.setattr(business_export, "export_package", refuse)
        response = client.get("/business/exports?start=2026-10-01&end=2026-10-31")
        assert response.status_code == status
        assert response.headers["cache-control"] == "no-store"
        assert not response.content.startswith(b"PK")


def test_noncanonical_source_identifier_cannot_form_archive_path():
    source = export.ExportSource(
        "../../outside", (DRAFT,), (ACTIVITY,), "message", text="unchanged"
    )
    with pytest.raises(ValueError):
        export.build_archive(snapshot(sources=(source,)), lambda _: None)


@pytest.mark.parametrize(
    "instant",
    [
        datetime(2026, 9, 10, 0, 17, tzinfo=timezone.utc),
        datetime(2026, 1, 1, 1, 17, tzinfo=timezone.utc),
    ],
)
def test_package_capture_is_canonical_utc_instant_not_record_date(monkeypatch, instant):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from argus.domain import store
    from argus.domain.business import authority
    from argus.domain.recording import canonical_groups

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(store, "datetime", Frozen)
    context = SimpleNamespace(
        owner_id="owner",
        actor=SimpleNamespace(space_id="space"),
        grant_id="grant",
        scope=object(),
    )
    authorized = SimpleNamespace(context=context, require=lambda capability: None)
    monkeypatch.setattr(authority, "authorize", lambda *args: authorized)
    monkeypatch.setattr(
        canonical_groups,
        "load",
        lambda *args, **kwargs: canonical_groups.ResolvedGroups([], {}, {}, {}),
    )
    pool = MagicMock()
    cursor = pool.connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [
        {"count": 0},
        {"name": "PRÁCTICA", "business_rnc": None},
    ]
    cursor.fetchall.side_effect = [
        [
            {
                "id": DRAFT,
                "version": 1,
                "state": "open",
                "activity_id": None,
                "resolution": {},
            }
        ],
        [],
        [],
        [],
    ]
    period = export.ExportPeriod(date(2025, 12, 1), date(2025, 12, 31))

    package = export.export_package(SimpleNamespace(pool=pool), context, period, None)
    manifest = json.loads(unpack(package.content)["manifest.json"])

    assert package.captured_at == instant
    assert (package.business_name, package.business_rnc) == ("PRÁCTICA", None)
    assert manifest["captured_at"] == instant.isoformat()
    assert manifest["period"]["start"] == "2025-12-01"
    assert manifest["period"]["end"] == "2025-12-31"
    assert manifest["records"] == []
    assert manifest["unresolved_drafts"][0]["occurred_on"] is None


def test_personal_purchase_leaves_the_business_sheet_for_personal_csv():
    personal_activity, personal_source = UUID(int=5), UUID(int=6)
    files = unpack(
        export.build_archive(
            snapshot(
                activities=(
                    activity(),
                    activity(activity_id=str(personal_activity), personal="yes"),
                ),
                sources=(
                    *snapshot().sources,
                    export.ExportSource(
                        personal_source,
                        (UUID(int=7),),
                        (personal_activity,),
                        "message",
                        text="personal note",
                    ),
                ),
            ),
            lambda _: None,
        )
    )
    business = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    assert business[0] == list(export.SHEET_COLUMNS) and len(business) == 2
    assert business[1][export.SHEET_COLUMNS.index("Total")] == "850.00"
    personal = list(csv.reader(io.StringIO(files["personal.csv"].decode("utf-8-sig"))))
    assert personal == [
        list(export.PERSONAL_COLUMNS),
        [
            str(personal_activity),
            "2026-10-11",
            "850.00",
            "DOP",
            f"originals/{personal_source}.txt",
        ],
    ]
    assert files[f"originals/{personal_source}.txt"] == b"personal note"
    assert sheet_rows(files["records.xlsx"], 1) == business
    assert sheet_rows(files["records.xlsx"], 4) == personal
    manifest = json.loads(files["manifest.json"])
    assert [row["personal"] for row in manifest["records"]] == ["", "yes"]
    assert len(sheet_rows(files["records.xlsx"], 2)) == 3
    assert (
        manifest["files"]["personal.csv"]
        == hashlib.sha256(files["personal.csv"]).hexdigest()
    )


def test_the_accountants_606_yes_hands_a_personal_purchase_over_as_business():
    purchase, sale = UUID(int=5), UUID(int=6)
    # The sale is a Venta by its type, the one owner of purchase or sale.
    sold = FiscalRecord(
        activity_id=str(sale),
        activity_revision=1,
        draft_id=str(DRAFT),
        approved_revision=1,
        occurred_on=date(2026, 10, 11),
        amount="850.00",
        currency="DOP",
        kind="income",
        document_type="venta",
        facts=BusinessFacts(),
        declaration=None,
        source_ids=(),
    )
    files = unpack(
        export.build_archive(
            snapshot(
                activities=(
                    activity(),
                    activity(
                        activity_id=str(purchase), personal="yes", include_606="yes"
                    ),
                    activity(
                        activity_id=str(sale),
                        kind="income",
                        personal="yes",
                        include_606="yes",
                    ),
                ),
                fiscal_records=(sold,),
            ),
            lambda _: None,
        )
    )
    business = list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))
    assert len(business) == 3
    personal = list(csv.reader(io.StringIO(files["personal.csv"].decode("utf-8-sig"))))
    assert [row[0] for row in personal[1:]] == [str(sale)]


#: 10:30 in Santo Domingo.
EXPORTED = datetime(2026, 12, 15, 14, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("tax_id", ["132764196", "40238172650", None])
@pytest.mark.parametrize("named", [True, False])
def test_the_package_name_is_business_tax_id_period_and_minute(faker, tax_id, named):
    business = faker.company() if named else ""
    name = package_filename(
        business_name=business,
        business_rnc=tax_id,
        start=date(2025, 1, 1),
        end=date(2025, 12, 31),
        observed_at=EXPORTED,
        locale="es-419",
    )
    label = " - ".join(part for part in (business or "Mi negocio", tax_id) if part)
    assert name == f"{label} - 2025-01 a 2025-12 - 2026-12-15 1030.zip"


def test_windows_downloaded_in_the_same_minute_get_different_names(faker):
    windows = [
        (date(2024, 1, 1), date(2024, 12, 31)),
        (date(2025, 1, 1), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 10, 21)),
    ]
    names = [
        package_filename(
            business_name=faker.company(),
            business_rnc="132764196",
            start=start,
            end=end,
            observed_at=EXPORTED,
            locale="es-419",
        ).split(" - ")[-2:]
        for start, end in windows
    ]
    assert names == [
        ["2024-01 a 2024-12", "2026-12-15 1030.zip"],
        ["2025-01 a 2025-12", "2026-12-15 1030.zip"],
        ["2026-01-01 a 2026-10-21", "2026-12-15 1030.zip"],
    ]


def test_an_export_slot_is_released_after_success_and_an_error(export_client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from argus.api.routers import business_export

    client, _, _, _, _, content = export_client
    entered, release = Event(), Event()
    package = export.ExportPackage(content, "", None, NOW)

    def blocked(*_):
        entered.set()
        assert release.wait(10)
        return package

    monkeypatch.setattr(business_export, "export_package", blocked)
    query = "/business/exports?start=2026-10-01&end=2026-10-31"
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, query)
        try:
            assert entered.wait(5)
            second = pool.submit(client.get, query)
            reply = second.result(timeout=2)
            assert reply.status_code == 429
            assert reply.json()["detail"]["code"] == "too_many_requests"
            assert reply.headers["retry-after"] == "5"
        finally:
            release.set()
        assert first.result(timeout=5).status_code == 200

    def fail(*_):
        raise export.ExportLimit("export_archive_limit")

    monkeypatch.setattr(business_export, "export_package", fail)
    assert client.get(query).status_code == 413
    monkeypatch.setattr(business_export, "export_package", lambda *_: package)
    assert client.get(query).status_code == 200


def test_two_people_can_export_and_a_third_can_retry(export_client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock

    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.routers import business_export
    from fastapi import Request

    client, _, _, spaces, _, content = export_client
    entered, release = Event(), Event()
    lock, running = Lock(), []
    package = export.ExportPackage(content, "", None, NOW)

    def person(request: Request):
        return BusinessPerson(request.headers["x-test-person"], spaces)

    client.app.dependency_overrides[require_business_person] = person

    def blocked(*_):
        with lock:
            running.append(True)
            if len(running) == 2:
                entered.set()
        assert release.wait(10)
        return package

    monkeypatch.setattr(business_export, "export_package", blocked)
    query = "/business/exports?start=2026-10-01&end=2026-10-31"
    with ThreadPoolExecutor(max_workers=3) as pool:
        first, second = [
            pool.submit(client.get, query, headers={"x-test-person": person_id})
            for person_id in ("one", "two")
        ]
        try:
            assert entered.wait(5)
            refused = pool.submit(client.get, query, headers={"x-test-person": "three"})
            reply = refused.result(timeout=2)
            assert reply.status_code == 429
            assert reply.headers["retry-after"] == "5"
        finally:
            release.set()
        assert first.result(timeout=5).status_code == 200
        assert second.result(timeout=5).status_code == 200
    assert client.get(query, headers={"x-test-person": "three"}).status_code == 200


@pytest.mark.asyncio
async def test_disconnected_client_does_not_leave_export_slot_taken(export_client, monkeypatch):
    import asyncio
    from threading import Event

    from argus.api.routers import business_export
    from httpx import ASGITransport, AsyncClient

    client, _, _, _, _, content = export_client
    entered, release = Event(), Event()
    package = export.ExportPackage(content, "", None, NOW)

    def blocked(*_):
        entered.set()
        assert release.wait(10)
        return package

    monkeypatch.setattr(business_export, "export_package", blocked)
    query = "/business/exports?start=2026-10-01&end=2026-10-31"
    async with AsyncClient(transport=ASGITransport(app=client.app), base_url="http://test") as async_client:
        first = asyncio.create_task(async_client.get(query))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            first.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        # The synchronous build can finish after the client disconnects.
        for _ in range(100):
            reply = await async_client.get(query)
            if reply.status_code == 200:
                break
            assert reply.status_code == 429
            await asyncio.sleep(.01)
        else:
            pytest.fail("the next export was still refused")


class _ExportWorld:
    """A synthetic database and storage boundary for the real export entry point."""

    def __init__(self, monkeypatch):
        from copy import deepcopy
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from argus.domain.business import authority, transactions
        from argus.domain.business.contracts.facts import BusinessResolution
        from argus.domain.ingestion.documents import rebuilt, store_postgres
        from argus.domain.recording import canonical_groups, money_reads

        self.deepcopy = deepcopy
        self.context = SimpleNamespace(
            owner_id="owner",
            actor=SimpleNamespace(space_id="space"),
            grant_id="grant",
            scope=object(),
        )
        self.authority = SimpleNamespace(pool=MagicMock())
        self.db = self.authority.pool.connection.return_value.__enter__.return_value
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.cursor.execute.side_effect = self.query
        self.result = []
        self.cursor.fetchall.side_effect = lambda: deepcopy(self.result)
        self.cursor.fetchone.side_effect = lambda: deepcopy(self.result[0]) if self.result else None
        self.db.execute.return_value.fetchone.return_value = (1,)
        self.calls = []
        self.grants = 0
        self.locks = 0
        self.on_read = lambda path: None
        self.on_lock = lambda: None
        self.objects = SimpleNamespace(get=self.get)
        self.storage = {}
        self.sources = {}
        self.fiscal = practice_records()[0]
        self.activity = activity(amount=self.fiscal.amount)
        self.resolution = {
            "accepted_edit_version": 1,
            "business": BusinessResolution(
                facts=self.fiscal.facts,
                dgii=self.fiscal.declaration,
            ).model_dump(mode="json"),
        }
        self.period = export.ExportPeriod(date(2026, 10, 1), date(2026, 10, 31))
        monkeypatch.setattr(authority, "authorize", self.authorize)
        monkeypatch.setattr(transactions, "lock_owner", self.lock)
        monkeypatch.setattr(
            canonical_groups, "load",
            lambda *args, **kwargs: canonical_groups.ResolvedGroups([], {}, {}, {}),
        )
        monkeypatch.setattr(
            money_reads, "current_activities", lambda *_: (deepcopy(self.activity),)
        )
        # The fixture already holds an image's prepared copy. The older export
        # asks the image owner for that copy before it builds the archive.
        monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", lambda **_: None)
        monkeypatch.setattr(
            store_postgres.PostgresDocumentStore, "rebuilt",
            lambda _, **key: self.rebuilt(key["connection_id"]),
        )

    def authorize(self, *_):
        from types import SimpleNamespace

        self.grants += 1
        return SimpleNamespace(context=self.context, require=lambda capability: None)

    def lock(self, *_):
        self.locks += 1
        self.on_lock()

    def get(self, path):
        self.calls.append(path)
        content = self.storage.get(path)
        self.on_read(path)
        return content

    def rebuilt(self, connection_id):
        row = next(r for r in self.sources.values() if str(r["connection_id"]) == connection_id)
        return row["rebuilt_media_type"], self.get(row["rebuilt_path"])

    def source(self, n, media_type, content, *, rebuilt=None, missing=False):
        identifier, connection = UUID(int=100+n), UUID(int=200+n)
        digest = hashlib.sha256(content).hexdigest()
        path = f"sealed/owner/{digest}"
        row = {
            "id": identifier, "kind": "attachment", "text_content": None,
            "connection_id": connection, "live_connection": connection,
            "draft": {"filename": f"file-{n}", "sha256": digest, "media_type": media_type},
            "draft_ids": [DRAFT], "activity_ids": [ACTIVITY],
            "original_sha256": digest, "original_media_type": media_type,
            "source_path": path, "source_sha256": digest, "source_size_bytes": len(content),
            "legacy_size": None, "legacy_bytes": None, "legacy_sha256": None,
            "rebuilt_path": None, "rebuilt_media_type": None,
            "rebuilt_sha256": None, "rebuilt_size_bytes": None,
        }
        if not missing:
            self.storage[path] = content
        if rebuilt is not None:
            rebuilt_path = f"rebuilt/owner/{digest}"
            row.update(
                rebuilt_path=rebuilt_path, rebuilt_media_type="image/jpeg",
                rebuilt_sha256=hashlib.sha256(rebuilt).hexdigest(),
                rebuilt_size_bytes=len(rebuilt),
            )
            self.storage[rebuilt_path] = rebuilt
        self.sources[identifier] = row
        return identifier, path

    def note(self, n, content):
        identifier = UUID(int=100+n)
        self.sources[identifier] = {
            "id": identifier, "kind": "message", "text_content": content,
            "connection_id": None, "live_connection": None, "draft": None,
            "draft_ids": [DRAFT], "activity_ids": [ACTIVITY], "source_sha256": None,
        }
        return identifier

    def correct(self):
        self.resolution["accepted_edit_version"] += 1
        self.activity.update(
            revision=self.activity["revision"] + 1, amount="999.00", amount_minor=99900
        )

    def mark(self, personal, inclusion):
        facts = self.resolution["business"]["facts"]
        facts["business_share"] = {
            "state": "known", "value": {"kind": "none" if personal else "all"},
            "origin": "member_set", "source_ids": [str(SOURCE)],
        }
        if inclusion is not None:
            facts["fiscal"]["include_606"] = {
                "state": "known", "value": inclusion, "origin": "member_set",
                "source_ids": [str(SOURCE)],
            }

    def query(self, sql, params=()):
        sql = " ".join(sql.split())
        if sql.startswith("select count(*)"):
            result = [{"count": 1}]
        elif sql.startswith("select id,version,state,activity_id,resolution"):
            result = [{
                "id": DRAFT, "version": 2, "state": "accepted",
                "activity_id": ACTIVITY, "resolution": self.resolution,
            }]
        elif "array_agg(distinct l.draft_id)" in sql:
            result = list(self.sources.values())[:params[-1]]
        elif sql.startswith("select id,current_revision"):
            result = [{"id": ACTIVITY, "current_revision": self.activity["revision"]}]
        elif "state='accepted'" in sql and "select id," in sql:
            result = [{
                "id": DRAFT, "version": self.resolution["accepted_edit_version"],
                "resolution": self.resolution,
            }]
        elif sql.startswith("select name,business_rnc"):
            result = [{"name": "Taller Ensayo", "business_rnc": "199990013"}]
        elif sql.startswith("select e.id,e.activity_id,e.resolution"):
            result = [{
                "id": DRAFT, "activity_id": ACTIVITY, "resolution": self.resolution,
                "version": self.resolution["accepted_edit_version"],
                "after_facts": self.fiscal.facts.model_dump(mode="json"),
                "after_dgii": self.fiscal.declaration.model_dump(mode="json"),
            }]
        elif "from public.business_document_settlements" in sql or "dgii_rnc_lookup" in sql:
            result = []
        elif "from public.financial_document_extractions d" in sql:
            if "s.id=any" in sql:
                result = [self.sources[key] for key in params[0] if key in self.sources]
            else:
                result = [self.sources[params[1]]] if params[1] in self.sources else []
        else:
            raise AssertionError(f"Unexpected query: {sql}")
        self.result = self.deepcopy(result)

    def download(self):
        return export.export_package(self.authority, self.context, self.period, self.objects)


@pytest.fixture
def export_world(monkeypatch):
    return _ExportWorld(monkeypatch)


def test_correction_during_download_reuses_unchanged_originals(export_world):
    world = export_world
    first, first_path = world.source(1, "application/pdf", b"%PDF-synthetic")
    second, second_path = world.source(2, "application/xml", b"<synthetic/>")
    world.on_read = lambda path: world.correct() if len(world.calls) == 1 else None
    files = unpack(world.download().content)
    assert json.loads(files["manifest.json"])["records"][0]["amount"] == "999.00"
    assert files[f"originals/{first}.pdf"] == b"%PDF-synthetic"
    assert files[f"originals/{second}.xml"] == b"<synthetic/>"
    assert world.calls == [first_path, second_path]


@pytest.mark.parametrize("changed", ["digest", "path", "media"])
def test_correction_with_a_changed_pointer_downloads_only_the_new_bytes(export_world, changed):
    world = export_world
    first, first_path = world.source(1, "application/pdf", b"%PDF-old")
    second, second_path = world.source(2, "application/xml", b"<unchanged/>")
    next_content = b"%PDF-new" if changed == "digest" else b"%PDF-old"
    next_type = "application/xml" if changed == "media" else "application/pdf"
    digest = hashlib.sha256(next_content).hexdigest()
    next_path = f"owner/{UUID(int=201)}/{digest}" if changed == "path" else f"sealed/owner/{digest}"

    def change(path):
        if len(world.calls) == 1:
            world.source(1, next_type, next_content)
            world.sources[first]["source_path"] = next_path
            world.storage[next_path] = next_content
            world.correct()

    world.on_read = change
    files = unpack(world.download().content)
    extension = "xml" if changed == "media" else "pdf"
    assert files[f"originals/{first}.{extension}"] == next_content
    if changed == "media":
        assert f"originals/{first}.pdf" not in files
    assert files[f"originals/{second}.xml"] == b"<unchanged/>"
    assert world.calls == [first_path, second_path, next_path]


def test_a_second_correction_still_refuses_the_package(export_world):
    from argus.domain.business.authority import ActionError

    world = export_world
    _, path = world.source(1, "application/pdf", b"%PDF-synthetic")
    world.on_read = lambda _: world.correct() if len(world.calls) == 1 else None
    world.on_lock = lambda: world.correct() if world.locks == 2 else None
    with pytest.raises(ActionError, match="stale_version"):
        world.download()
    assert world.locks == 2
    assert world.calls == [path]


@pytest.mark.parametrize("change", ["personal", "include_606"])
def test_marks_during_download_agree_in_the_sheet_and_dgii(export_world, change):
    world = export_world
    _, path = world.source(1, "application/pdf", b"%PDF-synthetic")
    if change == "include_606":
        world.mark(True, True)
    world.on_read = lambda _: world.mark(True, False if change == "include_606" else None) if len(world.calls) == 1 else None
    files = unpack(world.download().content)
    manifest = json.loads(files["manifest.json"])
    [row] = manifest["records"]
    [fiscal] = manifest["dgii"]["reconciliation"]
    assert (row["personal"], row["include_606"]) == ("yes", "no" if change == "include_606" else "")
    assert (fiscal["disposition"], fiscal["reason"]) == ("excluded", "personal")
    assert len(list(csv.DictReader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))) == 0
    assert len(list(csv.DictReader(io.StringIO(files["personal.csv"].decode("utf-8-sig"))))) == 1
    assert world.calls == [path]


def test_over_source_limit_does_not_download_any_file(export_world, monkeypatch):
    world = export_world
    for n in range(3):
        world.source(n, "application/pdf", f"%PDF-{n}".encode())
    monkeypatch.setattr(export, "MAX_SOURCES", 2)
    with pytest.raises(export.ExportLimit, match="export_source_limit"):
        world.download()
    assert world.calls == []


def test_grant_checks_do_not_grow_per_file(export_world):
    world = export_world
    world.source(1, "application/pdf", b"%PDF-first")
    world.download()
    first = world.grants
    world.grants = 0
    for n in range(2, 6):
        world.source(n, "application/pdf", f"%PDF-{n}".encode())
    files = unpack(world.download().content)
    assert len(json.loads(files["manifest.json"])["sources"]) == 5
    assert world.grants == first == 4


def _mixed_sources(world):
    import base64
    from pathlib import Path

    pdf = (Path(__file__).parents[1] / "document_extraction_fixtures/statement-dop.pdf").read_bytes()
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQVDIGAACuAGcVHqFfAAAAAElFTkSuQmCC"
    )
    jpeg = base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcp"
        "LDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
        "MjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
        "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6"
        "Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
        "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5"
        "OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPE"
        "xcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDx6iiiuo5j/9k="
    )
    world.source(1, "application/pdf", pdf)
    world.source(2, "image/png", png, rebuilt=jpeg)
    world.source(3, "application/xml", b"<synthetic/>")
    world.note(4, "A synthetic note")
    world.source(5, "application/pdf", b"%PDF-missing", missing=True)


def test_mixed_handover_keeps_the_exact_original_entries(export_world):
    world = export_world
    _mixed_sources(world)
    files = unpack(world.download().content)
    manifest = json.loads(files["manifest.json"])
    expected = [
        (101, "attachment", "file-1", "application/pdf", "pdf",
         "e0d90e2e9872986b4b4619185ce3831ea5becd70cd96262cce43f6f285bcbd0b", 1716),
        (102, "attachment", "file-2", "image/jpeg", "jpg",
         "b07a3c05f1da14de133822539829e09c05ee132dfdbf9014007d08633644dde4", 632),
        (103, "attachment", "file-3", "application/xml", "xml",
         "f379da08cfdfee02ce46babf1f01e8fb6ec369cd72859c9af098616b9749b1f3", 12),
        (104, "message", None, None, "txt",
         "766c9462394c97f5822269ee36a72aa40688d738579eaf7dd088d1934aee3021", 16),
        (105, "attachment", "file-5", "application/pdf", None, None, None),
    ]
    entries = []
    for n, kind, name, media, suffix, digest, size in expected:
        identifier = str(UUID(int=n))
        path = f"originals/{identifier}.{suffix}" if suffix else None
        entry = {
            "source_id": identifier, "draft_ids": [str(DRAFT)],
            "activity_ids": [str(ACTIVITY)], "kind": kind,
            "original_filename": name, "media_type": media, "file": path,
            "sha256": digest, "availability": "included" if suffix else "unavailable",
        }
        if size is not None:
            entry["size_bytes"] = size
            assert hashlib.sha256(files[path]).hexdigest() == digest
        entries.append(entry)
    assert manifest["sources"] == entries
    assert not manifest["evidence_complete"]
    assert set(files) == {
        *(entry["file"] for entry in entries if entry["file"]),
        "records.csv", "personal.csv", "records.xlsx", "unresolved.csv", "manifest.json",
    }
    for path, digest in manifest["files"].items():
        assert hashlib.sha256(files[path]).hexdigest() == digest
