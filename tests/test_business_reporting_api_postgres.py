import csv
import io
import re
from decimal import Decimal
from urllib.parse import unquote
from uuid import uuid4

import pytest
from argus.api import documents as documents_api
from argus.api import ingestion
from argus.api.business import (
    BusinessPerson,
    require_business_person,
    require_business_surface,
)
from argus.api.business_drafts import DraftContext, require_drafts
from argus.api.business_reports import router
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.ingestion.hub import IngestionHub
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from tests import test_business_actions_postgres as shared
from tests import test_business_single_candidate_postgres as single
from tests.business.test_records_export_filename import one_stem
from tests.business_accept_support import seen_gaps
from tests.document_sources_support import source_objects
from tests.ingestion.whatsapp_support import RefusingExtractor
from tests.tax_id_support import business_rnc
from tests.test_business_dgii_postgres import cash_account
from tests.test_business_reporting_postgres import record_expense, viewer_context

users = shared.users
actions = shared.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]


@pytest.fixture
def client(actions, monkeypatch):
    service, context, _ = actions
    app = FastAPI()

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "synthetic-report"
        return await call_next(request)

    app.include_router(router, prefix="/business")
    selected = [context]
    app.dependency_overrides[require_drafts] = lambda: DraftContext(
        service,
        selected[0].actor.actor_id,
        str(selected[0].actor.space_id),
        selected[0].grant_id,
    )
    spaces = PostgresSpaceStore(service.authority.pool)
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        str(selected[0].actor.actor_id), spaces
    )
    app.dependency_overrides[require_business_surface] = lambda: None
    hub = IngestionHub(
        PostgresConnectionRepository(service.authority.pool),
        box=None,
        sink=service.imports,
        clock=service.imports.clock,
    )
    documents = DocumentsService(
        hub,
        PostgresDocumentStore(service.authority.pool, source_objects()),
        RefusingExtractor(),
    )
    monkeypatch.setattr(ingestion, "_hub", hub)
    monkeypatch.setattr(documents_api, "_service", documents)
    with TestClient(app) as http:
        yield http, selected


def query(http, **payload):
    response = http.post("/business/reports/query", json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_query_rejects_authority_and_unsupported_fields(client, actions):
    http, _ = client
    for payload in (
        {"actor_id": str(uuid4())},
        {"filters": {"payment_status": "paid"}},
        {"page_size": 20},
        {"filters": {"amount_min": 1.1}},
        {"filters": {"review_stages": [{}]}},
        {"filters": {"review_stages": [["exported"]]}},
    ):
        assert http.post("/business/reports/query", json=payload).status_code == 422
    assert query(http)["matching_count"] == 0


PURCHASES = {"record_families": ["purchase"], "currencies": ["DOP"]}
SEPTEMBER = {"kind": "custom", "from_date": "2026-09-01", "to_date": "2026-09-30"}


def export(http, filters=None, *, headers=None, **choice):
    body = {
        "report": {"schema_version": 2, "filters": filters or PURCHASES},
        "mode": "table",
        "columns": ["date", "gross_amount"],
        "format": "csv",
        **choice,
    }
    return http.post("/business/reports/export", json=body, headers=headers)


def preview(http, filters=None):
    response = http.post(
        "/business/reports/export/preview",
        json={"report": {"schema_version": 2, "filters": filters or PURCHASES}},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def lines(response):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_table_export_is_one_file_of_every_matching_record(client, actions):
    http, _ = client
    service, context, _ = actions
    for _ in range(26):
        record_expense(service, context)
    assert len(query(http, filters=PURCHASES)["items"]) == 25
    summary = preview(http)
    current = summary["table"]["current"]
    assert (current["record_count"], current["currencies"]) == (26, ["DOP"])
    assert "currency" not in [column["key"] for column in current["columns"]]
    assert summary["table"]["all"]["record_count"] == 26
    assert "currency" in [column["key"] for column in summary["table"]["all"]["columns"]]
    response = export(http)
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    written = lines(response)
    fallback, encoded = response.headers["content-disposition"].split(
        "; filename*=UTF-8''"
    )
    assert re.fullmatch(
        r"Colmado - Compras \d{4}-\d{2}-\d{2} a \d{4}-\d{2}-\d{2} - Registros - \d{4}-\d{2}-\d{2} \d{4}\.csv",
        unquote(encoded),
    )
    assert fallback == f'attachment; filename="{unquote(encoded)}"'
    assert written[0] == ["Emisor", "Fecha", "Total", "Moneda"]
    assert len(written) == 27
    assert {line[3] for line in written[1:]} == {"DOP"}
    excel = export(http, format="xlsx")
    assert excel.status_code == 200, excel.text
    assert excel.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert excel.content.startswith(b"PK")


def test_dgii_export_formats_the_same_606_records_and_ignores_other_filters(
    client, actions
):
    from argus.domain.business.fiscal_profile import set_profile

    from tests.test_business_declaration_after_approval_postgres import (
        PERIOD,
        account_funding,
        approved,
        captured,
        declared,
    )
    from tests.test_business_dgii_postgres import (
        PRACTICE_NAME,
        filer_change,
        handover_dgii,
    )

    http, _ = client
    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(context.owner_id, PRACTICE_NAME)
    filer = business_rnc()
    set_profile(service.authority, context, filer_change(filer), "rnc")
    funding = account_funding(cash_account(service, context))
    complete, version = captured(service, context, "B0100000031", funding)
    view = approved(service, context, complete, version)
    assert declared(
        service, context, complete, view.version, category="02", services_amount="1000.00"
    ).outcome == "applied"
    # With nothing pending the month prepares its 606; the file holds the same line.
    prepared, rows = handover_dgii(service, context, PERIOD)
    assert prepared["forms"]["606"]["status"] == "prepared_candidate"
    pending, version = captured(service, context, "B0100000032", funding)
    approved(service, context, pending, version)
    month = {**PURCHASES, "period": SEPTEMBER}
    answer = query(http, filters=month)
    assert {
        item["draft_id"]: (item["ready"], item["missing_fields"])
        for item in answer["items"]
    } == {
        str(complete): (True, []),
        str(pending): (False, ["expense_type"]),
    }
    card = answer["overview"]["needs_fiscal_data"]
    assert card == 1
    blank = query(http, filters={**month, "q": "    "})
    for field in ("items", "overview", "matching_count", "fiscal_totals"):
        assert blank[field] == answer[field]
    for draft, ncf, missing in (
        (complete, "B0100000031", 0),
        (pending, "B0100000032", 1),
    ):
        filtered = query(http, filters={**month, "q": ncf})
        assert filtered["matching_count"] == 1
        assert filtered["items"][0]["draft_id"] == str(draft)
        assert filtered["overview"]["needs_fiscal_data"] == missing
        assert filtered["overview"]["not_ready"] == missing
    unrelated = {**month, "q": "nothing matches this", "has_document": True}
    summary = preview(http, unrelated)["dgii"]
    assert (
        one_stem(summary.pop("filenames"))
        == f"{PRACTICE_NAME} - {filer} - Compras 2026-09 - DGII"
    )
    assert summary == {
        "form": "606",
        "currency": "DOP",
        "record_count": 1,
        "pending_count": card,
        "pending_fiscal_count": card,
        "pending_rate_count": 0,
        "pending_rate_currencies": [],
        "rnc_warning_count": 1,
        "rnc_supplier_count": 1,
        "rnc_suppliers": [
            {
                "name": "PRÁCTICA B0100000031",
                "rnc": "199990021",
                "estado": "sin verificar",
                "status": "rnc_unverified",
                "record_count": 1,
            }
        ],
    }
    assert card == 1
    response = export(
        http, unrelated, mode="dgii", columns=[], headers={"Accept-Language": "en"}
    )
    written = lines(response)
    header = response.headers["content-disposition"]
    fallback, encoded = header.split("; filename*=UTF-8''")
    assert re.fullmatch(
        rf'attachment; filename="PRACTICA Jose - {filer} - Purchases 2026-09 - DGII - \d{{4}}-\d{{2}}-\d{{2}} \d{{4}}\.csv"',
        fallback,
    )
    assert unquote(encoded) == fallback.removeprefix('attachment; filename="')[
        :-1
    ].replace("PRACTICA Jose", PRACTICE_NAME)
    assert written[0][:2] == ["RNC o Cédula", "Tipo Id"]
    (official,) = [list(row) for row in rows["606"]]
    assert (official[2], official[11], official[17], official[22]) == (
        "02",
        "0.00",
        "0.00",
        "01",
    )
    official[2] = "02 - GASTOS POR TRABAJOS, SUMINISTROS Y SERVICIOS"
    official[22] = "01 - EFECTIVO"
    official[5:7] = [official[5][:6], official[5][6:], official[6][:6], official[6][6:]]
    assert written[1:] == [official]


def test_preview_counts_a_receipt_waiting_in_the_bandeja(client, actions):
    http, _ = client
    every = {**PURCHASES, "period": {"kind": "all"}}
    assert preview(http, every)["bandeja_count"] == 0
    single._saved(actions, "expense")
    assert preview(http, every)["bandeja_count"] == 1


def test_viewer_can_read_but_not_export_and_revocation_stops_reads(
    client, actions, users
):
    http, selected = client
    service, context, _ = actions
    selected[0] = viewer_context(service, context, users["other"])
    query(http)
    assert export(http).status_code == 403
    assert (
        http.post(
            "/business/reports/export/preview", json={"report": {"filters": PURCHASES}}
        ).status_code
        == 403
    )
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set revoked_at=clock_timestamp() where id=%s",
            (selected[0].grant_id,),
        )
    denied = http.post("/business/reports/query", json={})
    assert denied.status_code == 404
    assert denied.json()["detail"]["code"] == "business_record_not_found"


@pytest.fixture
def exporter(client, actions, users):
    """``other`` works in the owner's Business through an Editor grant that
    exports. The grant's id."""

    from argus.domain.business.contracts.authority import TrustedActor

    _, selected = client
    service, context, _ = actions
    with service.authority.pool.connection() as db:
        grant = db.execute(
            "insert into public.business_client_grants"
            " (space_id,grantee_id,issuer_id,business_role,capabilities)"
            " values (%s,%s,%s,'editor',array['read','prepare','download','export'])"
            " returning id",
            (context.actor.space_id, users["other"], context.owner_id),
        ).fetchone()[0]
    selected[0] = service.resolve_actor(
        TrustedActor(
            actor_id=users["other"], actor_kind="member", space_id=context.actor.space_id
        ),
        grant_id=grant,
    )
    return grant


#: A change to the member's access, and what the preview answers once it
#: landed. A removed member's grant is deleted; a Lector reads and never exports.
ACCESS_LOST = {
    "removed member": (
        "delete from public.business_client_grants where id=%(grant)s",
        404,
        "business_record_not_found",
    ),
    "revoked grant": (
        "update public.business_client_grants set revoked_at=clock_timestamp() where id=%(grant)s",
        404,
        "business_record_not_found",
    ),
    "Lector": (
        "update public.business_client_grants set business_role='viewer' where id=%(grant)s",
        403,
        "business_permission_denied",
    ),
    "closed Business": (
        "update public.spaces set closed_at=clock_timestamp() where id=%(space)s",
        403,
        "business_closed",
    ),
}


def preview_refusal(http):
    response = http.post(
        "/business/reports/export/preview", json={"report": {"filters": PURCHASES}}
    )
    assert response.headers["cache-control"] == "no-store"
    return response.status_code, response.json()["detail"]["code"]


def test_the_preview_refuses_a_person_with_no_grant(client, actions, users):
    from dataclasses import replace

    http, selected = client
    _, context, _ = actions
    selected[0] = replace(
        context,
        actor=context.actor.model_copy(update={"actor_id": users["other"]}),
        grant_id=None,
    )
    assert preview_refusal(http) == (404, "business_record_not_found")


@pytest.mark.parametrize("lost", ACCESS_LOST)
def test_the_preview_refuses_access_lost_after_the_request_proved_it(
    client, actions, exporter, monkeypatch, lost
):
    from argus.domain.business import reporting_file

    http, _ = client
    service, context, _ = actions
    statement, status, code = ACCESS_LOST[lost]
    original = reporting_file.read_export_source

    def changed(*args, **kwargs):
        with service.authority.pool.connection() as db:
            db.execute(statement, {"grant": exporter, "space": context.actor.space_id})
        return original(*args, **kwargs)

    monkeypatch.setattr(reporting_file, "read_export_source", changed)
    try:
        assert preview_refusal(http) == (status, code)
    finally:
        with service.authority.pool.connection() as db:
            db.execute(
                "update public.spaces set closed_at=null where id=%s", (context.actor.space_id,)
            )


def test_no_access_change_lands_while_the_preview_reads(
    client, actions, exporter, monkeypatch
):
    """The preview proves the grant once at the start of its snapshot: the
    proof's share locks hold every change to the grant and the Business
    until the snapshot ends."""

    from argus.domain.business import reporting_store
    from psycopg.errors import LockNotAvailable

    http, _ = client
    service, context, _ = actions
    original = reporting_store.projected_records
    waited = []

    def changing(*args, **kwargs):
        for statement, _, _ in ACCESS_LOST.values():
            with service.authority.pool.connection() as db, db.transaction():
                db.execute("set local lock_timeout = '100ms'")
                with pytest.raises(LockNotAvailable):
                    db.execute(
                        statement, {"grant": exporter, "space": context.actor.space_id}
                    )
            waited.append(statement)
        return original(*args, **kwargs)

    monkeypatch.setattr(reporting_store, "projected_records", changing)
    assert preview(http)["bandeja_count"] == 0
    assert len(waited) == len(ACCESS_LOST)


def test_a_grant_whose_end_passes_while_the_records_are_read_is_refused(
    client, actions, exporter, monkeypatch
):
    """The query reads the records in the snapshot the preview reads them in,
    and nothing after it proves the grant again."""

    import time

    from argus.domain.business import reporting_store

    http, _ = client
    service, _, _ = actions
    read = reporting_store.projected_records

    def slow(*args, **kwargs):
        time.sleep(1.2)
        return read(*args, **kwargs)

    monkeypatch.setattr(reporting_store, "projected_records", slow)
    with service.authority.pool.connection() as db:
        db.execute(
            "update public.business_client_grants"
            " set expires_at=clock_timestamp() + interval '1 second' where id=%s",
            (exporter,),
        )
    response = http.post("/business/reports/query", json={})
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "business_record_not_found"


def test_export_rechecks_access_after_build_before_release(
    client, actions, exporter, monkeypatch
):
    from argus.domain.business import reporting_file

    http, _ = client
    service, context, _ = actions
    grant = exporter
    record_expense(service, context)
    assert export(http).status_code == 200
    original = reporting_file.build_file

    def revoked(*args, **kwargs):
        built = original(*args, **kwargs)
        with service.authority.pool.connection() as db:
            db.execute(
                "update public.business_client_grants set revoked_at=clock_timestamp() where id=%s",
                (grant,),
            )
        return built

    monkeypatch.setattr(reporting_file, "build_file", revoked)
    response = export(http)
    assert response.status_code == 404
    assert "content-disposition" not in response.headers


def test_export_refuses_a_column_the_tab_does_not_offer(client):
    http, _ = client
    sales = {"record_families": ["sale"], "currencies": ["DOP"]}
    response = export(http, sales, columns=["expense_type"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "business_export_column_unavailable"


def test_view_recipe_reopens_current_page_one(client, actions):
    http, _ = client
    service, context, _ = actions
    response = http.post(
        "/business/report-views",
        json={
            "name": "Expenses",
            "recipe": {"columns": ["gross_amount", "counterparty"]},
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    saved = response.json()
    assert "page" not in saved["recipe"]
    record_expense(service, context)
    result = query(http, **saved["recipe"])
    assert result["page"] == 1
    assert result["matching_count"] == 1


def test_posted_layout_and_saved_v2_view_keep_the_same_remaining_columns(client, actions):
    http, _ = client
    service, context, _ = actions
    layout = query(http, schema_version=2)["presentation"]
    expected = {
        "order": [
            "stage",
            *(
                key
                for key in layout["order"]
                if key not in {"stage", "missing", "funding"}
            ),
        ],
        "hidden": ["note", "fiscal_number"],
        "density": 56,
    }
    recipe = {
        "schema_version": 2,
        "presentation": {
            "order": ["missing", *expected["order"], "funding"],
            "hidden": ["note", "funding", "fiscal_number", "missing"],
            "density": 56,
        },
    }
    assert query(http, **recipe)["presentation"] == expected
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into argus_private.business_saved_report_views"
            " (space_id,actor_id,name,recipe) values (%s,%s,%s,%s)",
            (
                context.actor.space_id,
                context.actor.actor_id,
                "Legacy layout",
                Jsonb(recipe),
            ),
        )
    response = http.get("/business/report-views")
    assert response.status_code == 200, response.text
    [saved] = response.json()
    assert saved["recipe"]["presentation"] == expected
    assert query(http, **saved["recipe"])["presentation"] == expected


def test_validation_and_authorization_errors_are_never_cached(client, actions, users):
    http, selected = client
    invalid = http.post("/business/reports/query", json={"page": 0})
    missing_header = http.post("/business/report-views", json={"name": "Saved"})
    for response in (invalid, missing_header):
        assert response.status_code == 422
        assert response.headers.get("cache-control") == "no-store"
    service, context, _ = actions
    selected[0] = viewer_context(service, context, users["other"])
    response = export(http)
    assert response.status_code == 403
    assert response.headers.get("cache-control") == "no-store"


def test_http_amount_strings_preserve_large_money_and_aggregate_over_bigint(
    client, actions
):
    from datetime import datetime, timezone

    from argus.domain.recording.money_schemas import MoneyRequest, OwnerFunds

    http, _ = client
    service, context, _ = actions
    for amount in ("92233720368547758.07", "1.00"):
        service.imports.money.write_entered(
            user_id=context.owner_id,
            request=MoneyRequest(
                kind="expense",
                owner_funding=OwnerFunds(
                    owner_space_id=context.actor.space_id, currency="DOP"
                ),
                amount=amount,
                occurred_at=datetime(2026, 10, 1, 12, tzinfo=timezone.utc),
            ),
            idempotency_key=str(uuid4()),
            scope=context.scope,
        )
    single = query(
        http, filters={"currencies": ["DOP"], "amount_min": "92233720368547758.07"}
    )
    aggregate = query(http)
    assert single["matching_count"] == 1
    assert single["items"][0]["recorded_amount"] == "92233720368547758.07"
    first = next(
        total
        for total in single["totals"]
        if total["basis"] == "recorded_activity_amount"
    )
    combined = next(
        total
        for total in aggregate["totals"]
        if total["basis"] == "recorded_activity_amount"
    )
    assert first["amount_minor"] > 2**53
    assert first["known_amount"] == first["amount"] == "92233720368547758.07"
    assert combined["amount_minor"] > 2**63 - 1
    assert combined["known_amount"] == combined["amount"] == "92233720368547759.07"


def test_http_credit_amount_strings_are_signed_and_money_refund_stays_separate(
    client, actions
):
    from tests.test_business_dgii_postgres import ORACLE, approve, cash_account, reviewed

    http, _ = client
    service, context, _ = actions
    account = cash_account(service, context)
    purchase = approve(service, context, reviewed(service, context, account, 0))
    refund = approve(
        service, context, reviewed(service, context, account, 3, purchase.activity_id)
    )
    assert refund.outcome == "applied"
    answer = query(http)
    credit = next(
        total
        for total in answer["totals"]
        if total["basis"] == "document_credit_adjustment"
    )
    cash_refund = next(
        total
        for total in answer["totals"]
        if total["basis"] == "recorded_activity_amount" and total["kind"] == "refund"
    )
    expected = ORACLE["P04"]["gross"]
    assert credit["known_amount"] == credit["amount"] == "-" + expected
    assert cash_refund["known_amount"] == cash_refund["amount"] == expected


def document_backed_expense(service, context, *, personal):
    from argus.domain.business.contracts.actions import (
        ApproveExpense,
        MarkPersonal,
        ProposeActivity,
    )
    from argus.domain.business.contracts.facts import BusinessFactPatch

    evidence = shared.source(service, context)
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
                "receipt_state": "informal_receipt",
            }.items()
        }
    )
    key, lease = shared.prepare(
        service, context, [ProposeActivity(facts=facts, source_ids=(evidence,))]
    )
    proposed = service.execute(context, key, 0, lease=lease)
    assert proposed.outcome == "applied", proposed
    draft = proposed.draft_id
    version = service.dossier(context, draft).version
    if personal:
        marked = service.mark_personal(
            context, draft, MarkPersonal(version=version, personal=True), str(uuid4())
        )
        assert marked.outcome == "applied", marked
        version += 1
    approved = service.approve(
        context,
        draft,
        ApproveExpense(
            version=version,
            action="record_expense",
            accept_gaps=seen_gaps(service, context, draft),
        ),
        str(uuid4()),
    )
    assert approved.outcome == "applied", approved
    return str(approved.activity_id)


def test_personal_rows_stay_listed_but_count_in_no_total(client, actions):
    http, _ = client
    service, context, _ = actions
    business = document_backed_expense(service, context, personal=False)
    personal = document_backed_expense(service, context, personal=True)
    answer = query(http)
    assert answer["matching_count"] == 2
    rows = {row["linked_activity_ids"][0]: row for row in answer["items"]}
    assert (rows[business]["personal"], rows[personal]["personal"]) == (False, True)
    assert rows[personal]["date_basis"] == "document_issue"
    expenses = [total for total in answer["totals"] if total["kind"] == "expense"]
    assert {total["basis"] for total in expenses} >= {
        "recorded_activity_amount",
        "document_family_amount",
    }
    for total in expenses:
        assert (total["currency"], total["matching_count"], total["amount"]) == (
            "DOP",
            1,
            "850.00",
        )


def test_fiscal_totals_use_current_hand_entered_declaration_and_filtered_records(
    client, actions
):
    from argus.domain.business.contracts.actions import ReviewDraft
    from argus.domain.business.contracts.dgii import PurchaseReview

    from tests.test_business_dgii_postgres import approve, cash_account, reviewed
    from tests.test_business_fiscal_links_postgres import _saved_before_the_links

    http, _ = client
    service, context, _ = actions
    account = cash_account(service, context)
    first = approve(service, context, reviewed(service, context, account, 0))
    second = approve(service, context, reviewed(service, context, account, 1))
    sale = approve(service, context, reviewed(service, context, account, 4))
    assert first.outcome == second.outcome == sale.outcome == "applied"
    assert query(http)["matching_count"] == 3
    before = query(http, filters={"q": "P01"})
    assert before["matching_count"] == 1
    net = Decimal(before["items"][0]["net_amount"])

    def typed(goods: str) -> dict:
        changed = service.review(
            context,
            first.draft_id,
            ReviewDraft(
                version=service.dossier(context, first.draft_id).version,
                purchase=PurchaseReview(goods_amount=goods),
            ),
            str(uuid4()),
        )
        assert changed.outcome == "applied", changed
        return query(http, filters={"q": "P01"})

    # Older splits with both sides held stay partial until the next side save.
    _saved_before_the_links(
        service, context, first.draft_id, ("goods_amount", "services_amount"),
        goods_amount="12.34", services_amount="56.78",
    )
    open_sides = {
        item["basis"]: item for item in query(http, filters={"q": "P01"})["fiscal_totals"]
    }
    for basis, minor in (("goods", 1234), ("services", 5678)):
        assert open_sides[basis]["amount_minor"] is None
        assert open_sides[basis]["known_amount_minor"] == minor
        assert (open_sides[basis]["populated_count"], open_sides[basis]["unknown_count"]) == (1, 1)
    assert open_sides["itbis"]["amount_minor"] == 18000
    after = typed("12.34")
    assert after["matching_count"] == 1
    assert after["items"][0]["draft_id"] == str(first.draft_id)
    assert after["fingerprint"] != before["fingerprint"]
    assert after["totals"] == before["totals"]
    totals = {item["basis"]: item for item in after["fiscal_totals"]}
    services = int((net - Decimal("12.34")) * 100)
    for basis, expected in (("goods", 1234), ("services", services), ("itbis", 18000)):
        total = totals[basis]
        assert (total["currency"], total["kind"]) == ("DOP", "expense")
        assert total["amount_minor"] == expected
        assert (total["populated_count"], total["applicable_count"]) == (1, 1)
    sales = query(http, filters={"record_families": ["sale"]})
    assert sales["matching_count"] == 1
    assert {item["basis"] for item in sales["fiscal_totals"]} == {"itbis"}


def test_export_source_carries_rnc_registry_after_its_database_transaction(actions):
    from argus.domain.business.fiscal_profile import set_profile
    from argus.domain.business.reporting_file import summarize_export
    from argus.domain.business.reporting_query import ReportRequestV2
    from argus.domain.business.reporting_store import read_export_source

    from tests.test_business_declaration_after_approval_postgres import (
        SUPPLIER,
        account_funding,
        approved,
        captured,
        declared,
    )
    from tests.test_business_dgii_postgres import filer_change

    service, context, _ = actions
    space = PostgresSpaceStore(service.authority.pool).get(str(context.actor.space_id))
    assert space is not None
    set_profile(
        service.authority,
        context,
        filer_change(business_rnc(), name=space.name, previous_name=space.name),
        "rnc",
    )
    funding = account_funding(cash_account(service, context))
    for ncf in ("B0100000041", "B0100000042"):
        draft, version = captured(service, context, ncf, funding)
        view = approved(service, context, draft, version)
        assert (
            declared(
                service, context, draft, view.version, category="02", services_amount="1000.00"
            ).outcome
            == "applied"
        )
    request = ReportRequestV2(filters={**PURCHASES, "period": SEPTEMBER})
    with service.authority.pool.connection() as db:
        db.execute("delete from public.dgii_rnc where rnc=%s", (SUPPLIER,))
    missing = read_export_source(service.authority, context)
    assert SUPPLIER in missing.rnc_registry.entries
    assert missing.rnc_registry.lookup(SUPPLIER) is None
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into public.dgii_rnc (rnc,name,status,file_date) values (%s,%s,%s,%s)",
            (SUPPLIER, "Suplidor de prueba", "SUSPENDIDO", "2026-09-01"),
        )
    try:
        inactive = read_export_source(service.authority, context)
        with service.authority.pool.connection() as db:
            db.execute(
                "update public.dgii_rnc set status='ACTIVO' where rnc=%s", (SUPPLIER,)
            )
        old = summarize_export(missing, request).dgii
        frozen = summarize_export(inactive, request).dgii
        assert (old.rnc_warning_count, old.rnc_supplier_count) == (2, 1)
        assert old.rnc_suppliers[0].status == "rnc_unverified"
        assert (frozen.rnc_warning_count, frozen.rnc_supplier_count) == (2, 1)
        assert frozen.rnc_suppliers[0].name == "Suplidor de prueba"
        assert frozen.rnc_suppliers[0].estado == "SUSPENDIDO"
        assert frozen.rnc_suppliers[0].status == "rnc_inactive"
        fresh = summarize_export(
            read_export_source(service.authority, context), request
        ).dgii
        assert fresh.rnc_warning_count == fresh.rnc_supplier_count == 0
        assert fresh.rnc_suppliers == ()
    finally:
        with service.authority.pool.connection() as db:
            db.execute("delete from public.dgii_rnc where rnc=%s", (SUPPLIER,))


@pytest.mark.parametrize(
    "field,value",
    [
        ("funding_sources", ["synthetic-private"]),
        ("document_kinds", ["unknown"]),
        ("fiscal_classifications", ["B01"]),
        ("ready", True),
    ],
)
def test_old_posted_and_stored_filters_drop_only_retired_field(
    client, actions, field, value
):
    from loguru import logger

    http, _ = client
    service, context, _ = actions
    recipe = {"schema_version": 2, "filters": {"currencies": ["DOP"], field: value}}
    messages = []
    sink = logger.add(lambda event: messages.append(event.record["message"]))
    try:
        query(http, **recipe)
        assert f"Dropped retired report filter {field}" in messages
        messages.clear()
        with service.authority.pool.connection() as db:
            db.execute(
                "insert into argus_private.business_saved_report_views"
                " (space_id,actor_id,name,recipe) values (%s,%s,%s,%s)",
                (
                    context.actor.space_id,
                    context.actor.actor_id,
                    "Legacy filters",
                    Jsonb(recipe),
                ),
            )
        response = http.get("/business/report-views")
        assert response.status_code == 200, response.text
        [saved] = response.json()
        filters = saved["recipe"]["filters"]
        assert filters["currencies"] == ["DOP"]
        assert filters["ready"] is None
        if field != "ready":
            assert field not in filters
        assert f"Dropped retired report filter {field}" in messages
    finally:
        logger.remove(sink)
