"""Stored arrival and title across the Business routes that expose the same record."""

from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from argus.domain.business.ledger import business_day
from faker import Faker
from psycopg import Connection

from tests import test_business_document_type_postgres as documents
from tests import test_business_listos_postgres as listos
from tests.business.test_business_api import RECEIPT
from tests.business.test_records_file import xlsx
from tests.test_business_approve_unpaid_postgres import _export, _report
from tests.test_business_fiscal_routes_postgres import _lines, dgii_file, registros_export
from tests.test_business_receipt_uploader_routes_postgres import _emailed
from tests.test_financial_accounts_postgres import DSN

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig
web = documents.web


def test_first_message_arrival_survives_later_file_processing(
    rig, faker: Faker, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    _emailed(rig, monkeypatch, RECEIPT + faker.binary(length=16))
    [file] = [
        row
        for row in listos._get(rig, "/business/receipts", view="all")["items"]
        if row["media_type"] == "image/png"
    ]
    [delivery_id] = file["email_delivery_ids"]
    with Connection.connect(DSN) as db:
        [arrived] = db.execute(
            "update public.business_email_deliveries set received_at=received_at-interval '1 day'"
            " where id=%s returning received_at",
            (delivery_id,),
        ).fetchone()
        [saved, linked] = db.execute(
            "select (d.draft->>'created_at')::timestamptz,s.received_at"
            " from public.financial_document_extractions d join public.business_sources s"
            " on s.connection_id=d.connection_id where d.connection_id=%s and s.kind='attachment'"
            " order by s.received_at limit 1",
            (file["id"],),
        ).fetchone()
    assert arrived < min(saved, linked)
    item = listos._row(rig, file["id"])
    detail = listos._get(rig, f"/business/receipts/{file['id']}")
    dossier = listos._get(rig, f"/business/drafts/{detail['draft_id']}/dossier")
    overview = listos._get(rig, "/business/overview", **listos.PERIOD)
    arrivals = {
        "Bandeja": item["received_at"],
        "receipt": detail["received_at"],
        "dossier": dossier["origin"]["received_at"],
        "Inicio": overview["last_received_at"],
    }
    assert {
        surface: datetime.fromisoformat(at.replace("Z", "+00:00"))
        for surface, at in arrivals.items()
    } == dict.fromkeys(arrivals, arrived)


def test_an_earlier_message_sets_the_record_date_and_keeps_the_file_identity(
    rig, faker: Faker  # noqa: ANN001
) -> None:
    receipt = listos._read(rig)
    item = listos._named(rig, receipt)
    file_time = listos._row(rig, receipt)["received_at"]
    earlier = datetime.fromisoformat(file_time.replace("Z", "+00:00")) - timedelta(days=366)
    with patch("argus.domain.business.actions.captures.datetime", wraps=datetime) as clock:
        clock.now.return_value = earlier
        response = rig.client.post(
            f"{listos.API}/business/captures",
            json={"draft": item, "text": faker.sentence()},
            headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
        )
    assert response.status_code == 200, response.text
    dossier = listos._get(rig, f"/business/drafts/{item['draft_id']}/dossier")
    detail = listos._get(rig, f"/business/receipts/{receipt}")
    listed = listos._row(rig, receipt)
    assert dossier["original_connection_id"] == receipt
    assert dossier["origin"]["filename"] == detail["filename"] == listed["filename"]
    assert dossier["origin"]["received_at"] == detail["received_at"] == listed["received_at"]
    assert datetime.fromisoformat(detail["received_at"].replace("Z", "+00:00")) == earlier
    assert dossier["upload_year"] == business_day(earlier).year
    assert dossier["year_to_check"] and listed["bandeja_group"]["reason"] == "check_details"


def test_full_reviewed_title_survives_approval_and_finds_the_saved_record(
    rig, faker: Faker  # noqa: ANN001
) -> None:
    receipt = listos._read(rig)
    item = listos._named(rig, receipt)
    suffix = faker.lexify(text="????????????")
    counterparty = f"{faker.pystr(min_chars=201, max_chars=201)} {suffix}"
    reviewed = listos._review(
        rig, item, {"facts": {"counterparty": {"state": "known", "value": counterparty}}}
    )
    pending = listos._get(rig, "/business/search", q=suffix)["groups"][0]["rows"]
    detail = listos._get(rig, f"/business/receipts/{receipt}")
    assert (detail["merchant"], detail["title"]) == (counterparty, counterparty)
    assert [hit["title"] for hit in pending] == [reviewed["title"]] == [counterparty]
    assert detail["title_is_file_name"] is reviewed["title_is_file_name"] is False
    assert [hit["title_is_file_name"] for hit in pending] == [False]
    approved = listos._approve_alone(rig, {**item, "version": reviewed["version"]})
    assert approved.status_code == 200, approved.text
    activity = approved.json()["approval_result"]["activity_id"]
    dossier = listos._get(rig, f"/business/drafts/{item['draft_id']}/dossier")
    day = dossier["facts"]["occurred_on"]["value"]
    [listed] = listos._get(rig, "/business/expenses", **{"from": day, "to": day})["items"]
    detail = listos._get(rig, f"/business/expenses/{activity}")
    hits = listos._get(rig, "/business/search", q=suffix)
    titles = {
        "Bandeja": listos._row(rig, receipt)["title"],
        "dossier": dossier["title"],
        "Registros": _report(rig)["title"],
        "saved list": listed["merchant"],
        "saved detail": detail["merchant"],
        "saved search": next(
            (
                row["title"]
                for group in hits["groups"]
                if group["kind"] == "expenses"
                for row in group["rows"]
                if row["id"] == activity
            ),
            None,
        ),
    }
    assert titles == dict.fromkeys(titles, counterparty)


def test_registros_names_a_file_without_making_it_the_supplier(web) -> None:  # noqa: ANN001
    documents._own_rnc(web)
    day = "2026-09-03"
    receipt = documents._upload(web, documents.SUPPLIER_RNC, occurred_on=day)
    draft = receipt["draft_id"]
    facts = documents._facts("expense", "1180.00", day, documents._account(web))
    facts["counterparty"] = {"state": "unknown"}
    reviewed = documents._review(web, draft, {"facts": facts, "dgii": documents.PURCHASE_606})
    assert reviewed.status_code == 200, reviewed.text
    filename = receipt["filename"]
    assert filename and reviewed.json()["title"] == filename
    assert reviewed.json()["title_is_file_name"] is True
    documents._approve(web, draft, "record_expense")

    report = _report(web)
    row = listos._row(web, receipt["id"])
    assert (row["title"], row["title_is_file_name"]) == (filename, True)
    [saved_hit] = listos._get(web, "/business/search", q=filename)["groups"][0]["rows"]
    assert (saved_hit["title"], saved_hit["title_is_file_name"]) == (filename, True)
    assert "title_is_file_name" not in report
    [expense] = listos._get(web, "/business/expenses", **{"from": day, "to": day})["items"]
    assert "title_is_file_name" not in expense
    assert report["counterparty"] is None
    _, [record], _ = _export(web)
    assert record["Proveedor"] == ""
    [fiscal] = dgii_file(web, "purchase")
    assert fiscal["RNC o Cédula"] == documents.SUPPLIER_RNC
    assert filename not in fiscal.values()

    columns = ["counterparty", "date"]
    [csv_row] = _lines(registros_export(web, "purchase", "table", columns))
    workbook = registros_export(web, "purchase", "table", columns, fmt="xlsx")
    assert workbook.status_code == 200, workbook.text
    header, values = xlsx(workbook.content)
    names = [cell[1] for cell in header]
    assert (report["title"], csv_row["Emisor"], values[names.index("Emisor")][1]) == (
        filename, filename, filename,
    )
