import csv
import hashlib
import io
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import (
    ApproveExpense,
    ProposeActivity,
    ReviewDraft,
)
from argus.domain.business.contracts.dossier import AttachmentSource
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.export import ExportPeriod, export_package
from argus.domain.business.month_close import Settlement
from argus.domain.business.month_close_store import settle_document
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.objects import InMemorySourceObjects
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore

from tests import test_business_actions_postgres as shared
from tests.business_accept_support import seen_gaps
from tests.tax_id_support import business_rnc
from tests.test_business_spaces_migration_postgres import connection

users = shared.users
actions = shared.actions
pytestmark = shared.pytestmark
PERIOD = ExportPeriod(date(2026, 10, 1), date(2026, 10, 31))


def unpack(content):
    with ZipFile(io.BytesIO(content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def sheet(files):
    return list(csv.reader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))


@pytest.mark.owner_acts
def test_sheet_payment_state_follows_the_stored_settlement(actions):
    service, context, _ = actions
    draft, version = shared.create(service, context)
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "expense",
                "amount": "1250",
                "currency": "DOP",
                "occurred_on": "2026-10-26",
                "funding": {"kind": "owner_funds"},
                "business_share": {"kind": "all"},
            }.items()
        }
    )
    service.review(context, draft, ReviewDraft(version=version, facts=facts), "review")
    approved = service.approve(
        context,
        draft,
        ApproveExpense(
            version=version + 1,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft),
        ),
        "approve",
    )
    assert approved.outcome == "applied"
    files = unpack(
        export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
    )
    before = sheet(files)
    assert before[0][-2:] == ["Estado", "Pago"]
    assert before[1][-1] == "pendiente"
    activity_id = json.loads(files["manifest.json"])["records"][0]["activity_id"]
    settled = settle_document(
        service.authority,
        context,
        activity_id,
        Settlement("pagado", date(2026, 10, 26), "transferencia"),
    )
    assert settled["changed"] is True
    after = sheet(
        unpack(
            export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
        )
    )
    assert after[1][-1] == "pagado"
    assert after[1][:-1] == before[1][:-1]


@pytest.mark.owner_acts
def test_read_only_export_uses_canonical_owner_funds_and_exact_sources(actions):
    service, context, _ = actions
    draft, version = shared.create(service, context)
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "expense",
                "amount": "850",
                "currency": "DOP",
                "occurred_on": "2026-10-01",
                "funding": {"kind": "owner_funds"},
                "business_share": {"kind": "all"},
            }.items()
        }
    )
    assert (
        service.review(
            context, draft, ReviewDraft(version=version, facts=facts), "review"
        ).outcome
        == "applied"
    )
    approved = service.approve(
        context,
        draft,
        ApproveExpense(
            version=version + 1,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft),
        ),
        "approve",
    )
    assert approved.outcome == "applied"
    before = service.dossier(context, draft)
    files = unpack(
        export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
    )
    manifest = json.loads(files["manifest.json"])
    assert len(manifest["records"]) == 1
    row = manifest["records"][0]
    assert (
        row["kind"],
        row["funding"],
        row["amount"],
        row["currency"],
        row["account_ids"],
    ) == ("expense", "owner_funds", "850.00", "DOP", "")
    assert row["draft_ids"] == str(draft)
    assert manifest["unresolved_drafts"] == []
    assert set(row["source_ids"].split(";")) == {
        str(source.id) for source in before.sources
    }
    assert service.dossier(context, draft) == before
    assert export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content


def test_unknown_date_stays_outside_recorded_money_and_keeps_original(actions):
    service, context, _ = actions
    draft, _ = shared.create(service, context)
    files = unpack(
        export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
    )
    manifest = json.loads(files["manifest.json"])
    assert manifest["records"] == []
    assert manifest["unresolved_drafts"] == [
        {
            "draft_id": str(draft),
            "version": 1,
            "review_state": "open",
            "occurred_on": None,
            "reason": "date_unknown",
        }
    ]
    assert files[manifest["sources"][0]["file"]] == b"Paid 850 pesos"


def test_live_read_grant_required_and_no_foreign_owner_substitution(actions, users):
    service, context, grant = actions
    shared.create(service, context)
    with pytest.raises(ActionError, match="business_record_not_found"):
        export_package(
            service.authority,
            replace(context, owner_id=users["other"]),
            PERIOD,
            InMemorySourceObjects(),
        )
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set business_role='viewer' where id=%s",
            (grant,),
        )
    with pytest.raises(ActionError, match="business_permission_denied"):
        export_package(service.authority, context, PERIOD, InMemorySourceObjects())
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set revoked_at=now() where id=%s",
            (grant,),
        )
    with pytest.raises(ActionError, match="business_record_not_found"):
        export_package(service.authority, context, PERIOD, InMemorySourceObjects())


@pytest.fixture
def attachment(actions, request):
    return _add_attachment(actions, getattr(request, "param", "application/pdf"))


def _add_attachment(actions, media_type, objects=None, content=None, source_identifier=None):
    service, context, _ = actions
    with service.authority.pool.connection() as db:
        receipt = connection(db, context.owner_id, str(context.actor.space_id))
    from pathlib import Path

    content = content if content is not None else (
        (
            Path(__file__).parent / "document_extraction_fixtures/receipt-dop.png"
        ).read_bytes()
        if media_type == "image/png"
        else b"synthetic original\x00\xff"
    )
    objects = objects if objects is not None else InMemorySourceObjects()
    store = PostgresDocumentStore(service.authority.pool, objects)
    now = datetime.now(timezone.utc)
    assert store.capture(
        user_id=context.owner_id,
        draft=DocumentDraft(
            connection_id=receipt,
            filename="../original.pdf",
            media_type=media_type,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            created_at=now,
            updated_at=now,
        ),
        content=content,
    )
    source_id = service.record_source(
        context,
        str(uuid4()),
        AttachmentSource(
            id=source_identifier or uuid4(),
            channel="web",
            received_at=now,
            connection_id=UUID(receipt),
            filename="../original.pdf",
            media_type=media_type,
        ),
    )
    key, lease = shared.prepare(
        service,
        context,
        [
            ProposeActivity(
                facts=BusinessFactPatch(amount={"state": "unknown"}),
                source_ids=(source_id,),
            )
        ],
    )
    assert service.execute(context, key, 0, lease=lease).outcome == "applied"
    return objects, source_id, content


@pytest.mark.parametrize("available", [True, False])
def test_canonical_attachment_original_or_individual_unavailability(
    actions, attachment, available
):
    service, context, _ = actions
    objects, source_id, content = attachment
    if not available:
        objects.objects.clear()
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    manifest = json.loads(files["manifest.json"])
    source = manifest["sources"][0]
    assert source["availability"] == ("included" if available else "unavailable")
    if available:
        assert files[source["file"]] == content
        assert source["file"] == f"originals/{source_id}.pdf"
    else:
        assert source["file"] is None and not manifest["evidence_complete"]


@pytest.mark.parametrize("boundary", ["source", "release"])
def test_authorization_failure_aborts_instead_of_becoming_missing_evidence(
    actions, attachment, monkeypatch, boundary
):
    from argus.domain.business import authority

    service, context, _ = actions
    objects, _, _ = attachment
    original = authority.authorize
    count = 0

    def recheck(db, actor, grant_id=None):
        nonlocal count
        count += 1
        assert grant_id == context.grant_id
        if count == (3 if boundary == "source" else 4):
            raise ActionError("not_found", "business_record_not_found")
        return original(db, actor, grant_id)

    monkeypatch.setattr(authority, "authorize", recheck)
    with pytest.raises(ActionError, match="business_record_not_found"):
        export_package(service.authority, context, PERIOD, objects)
    assert count == (3 if boundary == "source" else 4)


def test_real_clock_grant_expiry_before_release_refuses_package(
    actions, attachment, monkeypatch
):
    import time

    service, context, grant = actions
    objects, _, _ = attachment
    with service.authority.pool.connection() as db:
        expiry = db.execute(
            "update public.business_client_grants set expires_at=clock_timestamp()+interval '2 seconds' where id=%s returning expires_at",
            (grant,),
        ).fetchone()[0]
    original = objects.get

    def delayed(path):
        content = original(path)
        time.sleep(max(0, (expiry - datetime.now(timezone.utc)).total_seconds()) + 0.1)
        return content

    monkeypatch.setattr(objects, "get", delayed)
    with pytest.raises(ActionError, match="business_record_not_found"):
        export_package(service.authority, context, PERIOD, objects)


def test_actual_export_api_read_only_accountant_anchor_and_no_fallback(actions, users):
    from types import SimpleNamespace

    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.business_drafts import DraftContext, require_drafts
    from argus.api.documents import require_saved_documents
    from argus.api.routers.business_export import router
    from argus.domain.business.spaces import PostgresSpaceStore
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    service, context, grant = actions
    draft, _ = shared.create(service, context)
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set business_role='viewer' where id=%s",
            (grant,),
        )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_drafts] = lambda: DraftContext(
        service, context.actor.actor_id
    )
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        str(context.actor.actor_id), PostgresSpaceStore(service.authority.pool)
    )
    app.dependency_overrides[require_saved_documents] = lambda: SimpleNamespace(
        store=SimpleNamespace(objects=InMemorySourceObjects())
    )

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "export-pg"
        return await call_next(request)

    query = "start=2026-10-01&end=2026-10-31"
    with TestClient(app) as client:
        assert client.get(f"/business/exports?{query}").status_code == 404
        refused = client.get(f"/business/exports?{query}&draft_id={draft}")
        assert refused.status_code == 403 and not refused.content.startswith(b"PK")
        with service.authority.pool.connection() as db:
            db.execute(
                "update public.business_client_grants set business_role='editor' where id=%s",
                (grant,),
            )
        result = client.get(f"/business/exports?{query}&draft_id={draft}")
        assert result.status_code == 200
        manifest = json.loads(unpack(result.content)["manifest.json"])
        assert manifest["unresolved_drafts"][0]["draft_id"] == str(draft)
        assert (
            client.get(f"/business/exports?{query}&draft_id={uuid4()}").status_code == 404
        )
        with service.authority.pool.connection() as db:
            db.execute(
                "update public.business_client_grants set revoked_at=now() where id=%s",
                (grant,),
            )
        denied = client.get(f"/business/exports?{query}&draft_id={draft}")
        assert denied.status_code == 404 and denied.headers["cache-control"] == "no-store"
        assert not denied.content.startswith(b"PK")


def test_foreign_business_draft_and_source_never_enter_export(actions, users):
    from argus.domain.business.contracts.authority import TrustedActor

    from tests.test_business_spaces_migration_postgres import space

    service, context, _ = actions
    local, _ = shared.create(service, context)
    with service.authority.pool.connection() as db:
        foreign_space = space(db, users["other"])
        db.execute(
            "insert into public.business_client_grants(space_id,grantee_id,issuer_id,business_role,capabilities) values(%s,%s,%s,'owner',array['read','prepare','approve'])",
            (foreign_space, users["other"], users["other"]),
        )
        db.execute(
            "insert into public.business_client_grants(space_id,grantee_id,issuer_id,capabilities) values(%s,%s,%s,ARRAY['read','prepare'])",
            (foreign_space, users["owner"], users["other"]),
        )
    foreign = service.resolve_actor(
        TrustedActor(actor_id=users["owner"], actor_kind="member", space_id=foreign_space)
    )
    foreign_draft, _ = shared.create(service, foreign)
    foreign_source = service.dossier(foreign, foreign_draft).sources[0].id
    with pytest.raises(ActionError, match="business_record_not_found"):
        service.context_for_draft(UUID(users["guest"]), foreign_draft)
    content = export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
    manifest = json.loads(unpack(content)["manifest.json"])
    assert [row["draft_id"] for row in manifest["unresolved_drafts"]] == [str(local)]
    assert str(foreign_draft) not in json.dumps(manifest)
    assert str(foreign_source) not in json.dumps(manifest)


def test_revocation_during_download_refuses_snapshot(actions, attachment, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    service, context, grant = actions
    objects, _, _ = attachment
    reading, release = Event(), Event()
    original = objects.get

    def held(path):
        reading.set()
        assert release.wait(5)
        return original(path)

    monkeypatch.setattr(objects, "get", held)
    with ThreadPoolExecutor(max_workers=1) as worker:
        exporting = worker.submit(
            export_package, service.authority, context, PERIOD, objects
        )
        try:
            assert reading.wait(5)
            with service.authority.pool.connection() as db:
                with db.transaction():
                    db.execute("set local lock_timeout='1s'")
                    db.execute(
                        "update public.business_client_grants set revoked_at=now() where id=%s",
                        (grant,),
                    )
        finally:
            release.set()
        with pytest.raises(ActionError, match="business_record_not_found"):
            exporting.result(timeout=5)
    with pytest.raises(ActionError, match="business_record_not_found"):
        export_package(service.authority, context, PERIOD, objects)


@pytest.mark.parametrize("attachment", ["image/png"], indirect=True)
def test_export_rebuilds_only_images_and_reuses_the_copy(actions, attachment):
    service, context, _ = actions
    objects, source_id, original = attachment
    before = dict(objects.objects)
    assert len(before) == 1
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    manifest = json.loads(files["manifest.json"])
    source = manifest["sources"][0]
    assert source["availability"] == "included"
    assert source["file"] == f"originals/{source_id}.jpg"
    assert files[source["file"]].startswith(b"\xff\xd8")
    assert files[source["file"]] != original
    assert all(objects.objects[path] == value for path, value in before.items())
    assert len(objects.objects) == 2
    after = dict(objects.objects)
    repeated = unpack(export_package(service.authority, context, PERIOD, objects).content)
    assert repeated[source["file"]] == files[source["file"]]
    assert objects.objects == after


@pytest.mark.parametrize("attachment", ["image/png"], indirect=True)
def test_failed_image_rebuild_never_serves_original(actions, attachment, monkeypatch):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    service, context, _ = actions
    objects, _, _ = attachment

    def failed(**_kwargs):
        raise DocumentExtractionError("image_unreadable")

    monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", failed)
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    source = json.loads(files["manifest.json"])["sources"][0]
    assert source["availability"] == "unavailable" and source["file"] is None
    assert len(objects.objects) == 1


@pytest.mark.parametrize(
    "attachment",
    [
        "application/pdf",
        "text/plain",
        "text/csv",
        "application/xml",
        "text/xml",
        "message/rfc822",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ],
    indirect=True,
)
def test_nonimage_exports_preserve_exact_original_without_producer(
    actions, attachment, monkeypatch
):
    from argus.domain.ingestion.documents import rebuilt

    service, context, _ = actions
    objects, _, content = attachment

    def forbidden(**_kwargs):
        pytest.fail("non-image export invoked image producer")

    monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", forbidden)
    before = dict(objects.objects)
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    source = json.loads(files["manifest.json"])["sources"][0]
    assert source["availability"] == "included"
    assert files[source["file"]] == content
    assert objects.objects == before


@pytest.mark.parametrize("attachment", ["image/png"], indirect=True)
@pytest.mark.parametrize("change", ["revocation", "disconnect", "identity"])
def test_export_rechecks_access_after_image_build(
    actions, attachment, monkeypatch, change
):
    from argus.domain.ingestion.documents import rebuilt

    service, context, grant = actions
    objects, _, _ = attachment
    original = rebuilt.ensure_rebuilt_image

    def changed(**kwargs):
        original(**kwargs)
        if change == "identity":
            import hashlib

            store = kwargs["store"]
            key = {name: kwargs[name] for name in ("user_id", "connection_id")}
            draft = store.draft(**key)
            content = store.source(**key) + b"changed source"
            store.forget(**key)
            store.capture(
                user_id=context.owner_id,
                draft=draft.model_copy(
                    update={
                        "sha256": hashlib.sha256(content).hexdigest(),
                        "size_bytes": len(content),
                    }
                ),
                content=content,
            )
            return
        with service.authority.pool.connection() as db:
            db.execute("set local lock_timeout='1s'")
            if change == "revocation":
                db.execute(
                    "update public.business_client_grants set revoked_at=now() where id=%s",
                    (grant,),
                )
            else:
                db.execute(
                    "update public.financial_source_connections set status='disconnected',disconnected_at=now() where id=%s",
                    (kwargs["connection_id"],),
                )

    monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", changed)
    if change == "revocation":
        with pytest.raises(ActionError, match="business_record_not_found"):
            export_package(service.authority, context, PERIOD, objects)
    else:
        files = unpack(export_package(service.authority, context, PERIOD, objects).content)
        source = json.loads(files["manifest.json"])["sources"][0]
        assert source["availability"] == (
            "source_changed" if change == "identity" else "unavailable"
        )
        assert source["file"] is None


def test_legacy_inline_nonimage_export_keeps_verified_bytes(actions, attachment):
    service, context, _ = actions
    objects, source_id, content = attachment
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.financial_document_extractions d set source_bytes=%s,"
            "source_bucket=null,source_path=null,source_media_type=null,"
            "source_size_bytes=null,source_sha256=null from public.business_sources s "
            "where s.connection_id=d.connection_id and s.id=%s",
            (content, source_id),
        )
    objects.objects.clear()
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    source = json.loads(files["manifest.json"])["sources"][0]
    assert files[source["file"]] == content
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.financial_document_extractions d set source_bytes=%s "
            "from public.business_sources s where s.connection_id=d.connection_id and s.id=%s",
            (b"corrupted", source_id),
        )
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    source = json.loads(files["manifest.json"])["sources"][0]
    assert source["availability"] == "unavailable" and source["file"] is None


@pytest.mark.owner_acts
def test_personal_purchase_is_handed_over_apart_with_its_original(actions):
    from argus.domain.business.export import PERSONAL_COLUMNS, SHEET_COLUMNS

    from tests.test_business_reporting_postgres import record_personal_expense

    service, context, _ = actions
    draft, version = shared.create(service, context)
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "expense",
                "amount": "1250",
                "currency": "DOP",
                "occurred_on": "2026-10-26",
                "funding": {"kind": "owner_funds"},
                "business_share": {"kind": "all"},
            }.items()
        }
    )
    service.review(context, draft, ReviewDraft(version=version, facts=facts), "review")
    business = service.approve(
        context,
        draft,
        ApproveExpense(
            version=version + 1,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft),
        ),
        "approve",
    )
    assert business.outcome == "applied"
    _, personal = record_personal_expense(service, context)
    files = unpack(
        export_package(service.authority, context, PERIOD, InMemorySourceObjects()).content
    )
    rows = sheet(files)
    assert rows[0] == list(SHEET_COLUMNS) and len(rows) == 2
    assert rows[1][SHEET_COLUMNS.index("Total")] == "1250.00"
    manifest = json.loads(files["manifest.json"])
    records = {row["activity_id"]: row for row in manifest["records"]}
    assert records[personal]["personal"] == "yes"
    assert records[str(business.activity_id)]["personal"] == "no"
    included = {source["source_id"]: source for source in manifest["sources"]}
    linked = records[personal]["source_ids"].split(";")
    message = next(source for source in linked if included[source]["kind"] == "message")
    assert files[included[message]["file"]] == b"Paid 850 pesos"
    handed = list(csv.reader(io.StringIO(files["personal.csv"].decode("utf-8-sig"))))
    assert handed[0] == list(PERSONAL_COLUMNS) and len(handed) == 2
    assert handed[1][:4] == [personal, "2026-10-01", "850.00", "DOP"]
    assert set(handed[1][4].split(";")) == {included[source]["file"] for source in linked}
    disposition = {
        item["activity_id"]: (item["disposition"], item["reason"])
        for item in manifest["dgii"]["reconciliation"]
    }
    assert disposition[personal] == ("excluded", "personal")
    assert disposition[str(business.activity_id)] != ("excluded", "personal")


@pytest.mark.owner_acts
def test_a_download_writes_no_dgii_line_and_the_purchase_stays_ready(actions):
    from argus.domain.business.fiscal_profile import set_profile
    from argus.domain.business.reporting_query import ReportRequest
    from argus.domain.business.reporting_store import read_report
    from argus.domain.business.spaces import PostgresSpaceStore

    from tests import test_business_dgii_postgres as dgii

    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(
        context.owner_id, dgii.PRACTICE_NAME
    )
    set_profile(service.authority, context, dgii.filer_change(business_rnc()), "rnc")
    account = dgii.cash_account(service, context)
    draft = dgii.reviewed(service, context, account)
    assert dgii.approve(service, context, draft).outcome == "applied"
    files = unpack(
        export_package(
            service.authority,
            context,
            ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
            InMemorySourceObjects(),
        ).content
    )
    assert json.loads(files["manifest.json"])["dgii"]["forms"]["606"]["status"] == (
        "prepared_candidate"
    )
    assert [name for name in files if name.startswith("dgii/")] == []
    with service.authority.pool.connection() as db:
        assert db.execute(
            "select count(*) from public.business_dgii_export_lines where space_id=%s",
            (context.actor.space_id,),
        ).fetchone() == (0,)
    [row] = read_report(service.authority, context, ReportRequest()).items
    assert (row.draft_id, row.stage) == (str(draft[0]), "ready_for_export")



def test_another_read_and_owner_lock_complete_during_download(actions, attachment, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from argus.domain.business.authority import BusinessAuthority
    from argus.domain.business.transactions import lock_owner
    from psycopg_pool import ConnectionPool

    service, context, grant = actions
    objects, _, _ = attachment
    reading, release = Event(), Event()
    original = objects.get

    def held(path):
        reading.set()
        assert release.wait(10)
        return original(path)

    monkeypatch.setattr(objects, "get", held)
    with ConnectionPool(shared.shared.DSN, min_size=1, max_size=1, timeout=2) as pool:
        authority = BusinessAuthority(pool)
        with ThreadPoolExecutor(max_workers=1) as worker:
            exporting = worker.submit(export_package, authority, context, PERIOD, objects)
            try:
                assert reading.wait(5)
                assert authority.resolve_actor(context.actor, grant_id=grant).owner_id == context.owner_id
                with pool.connection() as db, db.transaction():
                    db.execute("set local lock_timeout='1s'")
                    lock_owner(db, context.owner_id)
            finally:
                release.set()
            assert exporting.result(timeout=10).content.startswith(b"PK")


def test_disconnection_during_download_does_not_ship_its_bytes(actions, attachment, monkeypatch):
    service, context, _ = actions
    objects, source_id, _ = attachment
    original = objects.get

    def disconnected(path):
        content = original(path)
        with service.authority.pool.connection() as db:
            db.execute("set local lock_timeout='1s'")
            db.execute(
                "update public.financial_source_connections c set status='disconnected',disconnected_at=now() "
                "from public.business_sources s where c.id=s.connection_id and s.id=%s",
                (source_id,),
            )
        return content

    monkeypatch.setattr(objects, "get", disconnected)
    files = unpack(export_package(service.authority, context, PERIOD, objects).content)
    item = json.loads(files["manifest.json"])["sources"][0]
    assert (item["availability"], item["file"]) == ("unavailable", None)


def test_rebuilt_image_is_downloaded_once_per_package(actions, monkeypatch):
    service, context, _ = actions
    objects, source, _ = _add_attachment(actions, "image/png")
    before = unpack(export_package(service.authority, context, PERIOD, objects).content)
    original = objects.get
    reads = []

    def counted(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(objects, "get", counted)
    after = unpack(export_package(service.authority, context, PERIOD, objects).content)
    assert after[f"originals/{source}.jpg"] == before[f"originals/{source}.jpg"]
    assert len(reads) == 1 and reads[0].startswith("rebuilt/")


def test_source_budget_leaves_room_for_later_small_files(actions, monkeypatch):
    from argus.domain.business import export
    from argus.domain.ingestion.documents.rebuilt import ensure_rebuilt_image

    service, context, _ = actions
    objects = InMemorySourceObjects()
    first = uuid4().int & ~255
    originals = [
        _add_attachment(
            actions, "application/pdf", objects,
            bytes([i + 1]) * export.MAX_SOURCE_BYTES, UUID(int=first + i),
        )
        for i in range(4)
    ]
    _, photo, _ = _add_attachment(
        actions, "image/png", objects, source_identifier=UUID(int=first + 4)
    )
    with service.authority.pool.connection() as db:
        (photo_connection,) = db.execute(
            "select connection_id from public.business_sources where id=%s", (photo,)
        ).fetchone()
    ensure_rebuilt_image(
        store=PostgresDocumentStore(service.authority.pool, objects),
        user_id=context.owner_id, connection_id=str(photo_connection),
    )
    _, oversized, large = _add_attachment(
        actions, "application/pdf", objects, b"x" * export.MAX_SOURCE_BYTES,
        UUID(int=first + 5),
    )
    _, small, _ = _add_attachment(
        actions, "application/xml", objects, b"<test/>", UUID(int=first + 6)
    )
    shared.create(service, context)  # Text counts too.
    gets = []
    original = objects.get

    def counted(path):
        gets.append(path)
        return original(path)

    monkeypatch.setattr(objects, "get", counted)
    manifest = json.loads(unpack(export_package(service.authority, context, PERIOD, objects).content)["manifest.json"])
    entries = {UUID(item["source_id"]): item for item in manifest["sources"]}
    assert all(entries[source]["availability"] == "included" for _, source, _ in originals)
    assert entries[photo]["availability"] == entries[small]["availability"] == "included"
    assert entries[oversized]["availability"] == "size_limit"
    assert not any(path.endswith(hashlib.sha256(large).hexdigest()) for path in gets)
    assert len([path for path in gets if path.startswith("rebuilt/")]) == 1
    assert sum(entry.get("size_bytes", 0) for entry in entries.values()) <= export.MAX_TOTAL_BYTES


def test_a_source_lost_during_preparation_leaves_room_for_skipped_source(actions, monkeypatch):
    from argus.domain.business import export

    service, context, _ = actions
    objects = InMemorySourceObjects()
    first = uuid4().int & ~255
    _, removed, _ = _add_attachment(
        actions, "application/pdf", objects, b"first!", UUID(int=first)
    )
    _, skipped, _ = _add_attachment(
        actions, "application/pdf", objects, b"other", UUID(int=first + 1)
    )
    _, small, content = _add_attachment(
        actions, "application/xml", objects, b"tiny", UUID(int=first + 2)
    )
    monkeypatch.setattr(export, "MAX_TOTAL_BYTES", 10)
    original = objects.get
    third_hash = hashlib.sha256(content).hexdigest()
    reads = []

    def changed(path):
        reads.append(path)
        if path.endswith(third_hash):
            with service.authority.pool.connection() as db:
                db.execute(
                    "update public.financial_source_connections c set status='disconnected',disconnected_at=now() "
                    "from public.business_sources s where c.id=s.connection_id and s.id=%s",
                    (removed,),
                )
        return original(path)

    monkeypatch.setattr(objects, "get", changed)
    manifest = json.loads(unpack(export_package(service.authority, context, PERIOD, objects).content)["manifest.json"])
    entries = {UUID(item["source_id"]): item for item in manifest["sources"]}
    assert entries[removed]["availability"] == "unavailable"
    assert entries[skipped]["availability"] == entries[small]["availability"] == "included"
    assert len(reads) == 3


@pytest.mark.owner_acts
@pytest.mark.parametrize("change", ["personal", "include_606"])
def test_accepted_marks_changed_by_a_person_during_a_download(
    actions, users, attachment, monkeypatch, change
):
    from argus.domain.business.contracts.actions import (
        DecideFiscalInclusion,
        MarkPersonal,
    )
    from argus.domain.business.contracts.authority import TrustedActor

    from tests.test_business_dgii_postgres import approve, cash_account, reviewed

    service, context, _ = actions
    objects, source, content = attachment
    purchase = reviewed(service, context, cash_account(service, context))
    draft = purchase[0]
    approved = approve(service, context, purchase)
    assert approved.outcome == "applied", approved

    def mark_personal():
        result = service.mark_personal(
            context, draft,
            MarkPersonal(version=service.dossier(context, draft).version, personal=True),
            str(uuid4()),
        )
        assert result.outcome == "applied", result

    def include(answer):
        result = service.decide_606(
            accountant, draft,
            DecideFiscalInclusion(version=service.dossier(context, draft).version, include=answer),
            str(uuid4()),
        )
        assert result.outcome == "applied", result

    if change == "include_606":
        with service.authority.pool.connection() as db:
            grant = db.execute(
                "insert into public.business_client_grants"
                " (space_id,grantee_id,issuer_id,business_role)"
                " values(%s,%s,%s,'editor') returning id",
                (context.actor.space_id, users["other"], context.owner_id),
            ).fetchone()[0]
        accountant = service.resolve_actor(
            TrustedActor(actor_id=users["other"], actor_kind="member", space_id=context.actor.space_id),
            grant_id=grant,
        )
        mark_personal()
        include(True)

    original = objects.get
    reads = []

    def changed(path):
        reads.append(path)
        value = original(path)
        if len(reads) == 1:
            mark_personal() if change == "personal" else include(False)
        return value

    monkeypatch.setattr(objects, "get", changed)
    period = ExportPeriod(date(2026, 9, 1), date(2026, 9, 30))
    files = unpack(export_package(service.authority, context, period, objects).content)
    manifest = json.loads(files["manifest.json"])
    [row] = manifest["records"]
    [fiscal] = manifest["dgii"]["reconciliation"]
    assert row["personal"] == "yes"
    assert row["include_606"] == ("no" if change == "include_606" else "")
    assert (fiscal["disposition"], fiscal["reason"]) == ("excluded", "personal")
    assert len(sheet(files)) == 1
    assert files[f"originals/{source}.pdf"] == content
    assert len(reads) == 1
