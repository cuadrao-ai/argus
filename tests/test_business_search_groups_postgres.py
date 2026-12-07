"""Over HTTP on the real app, Auth and Postgres: GET /business/search?q=
answers in groups from the search index. Each row takes its title, Bandeja
label and 606 answers from their owners, read for the rows shown only, so the
number of statements never grows with the number of matches."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest

from tests import test_financial_accounts_postgres as shared
from tests.test_business_document_type_postgres import (  # noqa: F401
    API,
    PURCHASE_606,
    SALE_607,
    SUPPLIER_RNC,
    _account,
    _approve,
    _capture,
    _dossier,
    _facts,
    _headers,
    _own_rnc,
    _review,
    _upload,
    pytestmark,
    web,
)
from tests.test_business_scope_switch_routes_postgres import GRANT

ROW = {
    "id",
    "kind",
    "title",
    "label",
    "media_type",
    "amount",
    "currency",
    "date",
    "received_at",
    "dgii_606",
    "note_snippet",
    "receipt_id",
    "draft_id",
    "expense_id",
}


def _search(world, q: str, headers: dict | None = None):  # noqa: ANN001, ANN202
    return world.client.get(
        f"{API}/business/search",
        params={"q": q},
        headers=headers or world.alice.headers,
    )


def _groups(world, q: str) -> dict[str, dict]:  # noqa: ANN001
    found = _search(world, q)
    assert found.status_code == 200, found.text
    return {group["kind"]: group for group in found.json()["groups"]}


def _note(world, draft_id: str, note: str) -> None:  # noqa: ANN001
    noted = world.client.put(
        f"{API}/business/drafts/{draft_id}/current-note",
        headers=_headers(world),
        json={"expected_version": _dossier(world, draft_id)["version"], "note": note},
    )
    assert noted.status_code == 200, noted.text


def _bought(world, account: str, counterparty: str) -> dict:  # noqa: ANN001
    receipt = _upload(world, SUPPLIER_RNC)
    reviewed = _review(
        world,
        receipt["draft_id"],
        {
            "facts": {
                **_facts("expense", "1180.00", "2026-09-03", account),
                "counterparty": {"state": "known", "value": counterparty},
            },
            "dgii": PURCHASE_606,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(world, receipt["draft_id"], "record_expense")
    return receipt


def _receipt(world, receipt_id: str) -> dict:  # noqa: ANN001
    shown = world.client.get(
        f"{API}/business/receipts/{receipt_id}", headers=world.alice.headers
    )
    assert shown.status_code == 200, shown.text
    return shown.json()


def _label(world, receipt_id: str) -> str | None:  # noqa: ANN001
    return (_receipt(world, receipt_id).get("bandeja_group") or {}).get("label")


@contextmanager
def _statements():  # noqa: ANN202
    """Every SQL statement the app sends while the block runs."""

    sent: list[object] = []
    execute = psycopg.Cursor.execute

    def counted(self, query, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        sent.append(query)
        return execute(self, query, *args, **kwargs)

    with patch.object(psycopg.Cursor, "execute", counted):
        yield sent


@contextmanager
def _rows_read():  # noqa: ANN202
    """How many rows each statement the app sends while the block runs reads."""

    read: list[tuple[int, object]] = []
    execute = psycopg.Cursor.execute

    def counted(self, query, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        result = execute(self, query, *args, **kwargs)
        if self.description is not None:
            read.append((self.rowcount, query))
        return result

    with patch.object(psycopg.Cursor, "execute", counted):
        yield read


def _number(draft_id: str, number: int) -> None:
    """The draft's comprobante number, as a read that found another one."""

    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_import_events set resolution = jsonb_set("
            "resolution, '{business,facts,fiscal,ncf,value}', to_jsonb(%s::text))"
            " where id = %s",
            (f"B01{number:08d}", draft_id),
        )


def _clone_documents(document_id: str, count: int) -> None:
    """``count`` more uploads of the same file, older than every real one, so
    they match the same words and are never among the rows a group shows."""

    with psycopg.connect(shared.DSN) as db:
        columns = [
            name
            for (name,) in db.execute(
                "select column_name from information_schema.columns"
                " where table_schema='public'"
                " and table_name='financial_document_extractions'"
                " and column_name not in ('connection_id', 'draft', 'preparation_binding')"
                " order by ordinal_position"
            )
        ]
        listed = ", ".join(columns)
        copied = ", ".join(f"d.{name}" for name in columns)
        db.execute(
            f"""with made as (
                insert into public.financial_source_connections
                    (id, user_id, source, status, label, external_ref,
                     owner_space_id, created_at, updated_at)
                select gen_random_uuid(), c.user_id, c.source, c.status, c.label,
                    c.external_ref || '-' || n, c.owner_space_id,
                    c.created_at - make_interval(days => 30 + n), c.updated_at
                from public.financial_source_connections c,
                    generate_series(1, %s) n
                where c.id = %s
                returning id
            )
            insert into public.financial_document_extractions
                (connection_id, draft, {listed})
            select made.id,
                case when d.draft ? 'connection_id'
                    then jsonb_set(d.draft, '{{connection_id}}', to_jsonb(made.id::text))
                    else d.draft end,
                {copied}
            from made, public.financial_document_extractions d
            where d.connection_id = %s""",
            (count, document_id, document_id),
        )


def test_groups_carry_totals_five_rows_and_each_fact_from_its_owner(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    account = _account(web)
    bought = _bought(web, account, "Ferretería Ochoa")
    waiting = [_upload(web, SUPPLIER_RNC) for _ in range(6)]

    groups = _groups(web, "documento")
    assert list(groups) == ["expenses", "documents"]
    documents = groups["documents"]
    assert (documents["total"], len(documents["rows"])) == (6, 5)
    assert {row["id"] for row in documents["rows"]} <= {item["id"] for item in waiting}
    for row in documents["rows"]:
        assert set(row) == ROW
        shown = _receipt(web, row["id"])
        assert row["label"] == shown["bandeja_group"]["label"] is not None
        assert (row["title"], row["amount"], row["currency"], row["date"]) == (
            shown["title"],
            shown["amount"],
            shown["currency"],
            shown["occurred_on"],
        )
        assert row["media_type"] == shown["media_type"] == "image/png"
        assert row["dgii_606"] is None

    [expense] = groups["expenses"]["rows"]
    detail = web.client.get(
        f"{API}/business/expenses/{expense['id']}", headers=web.alice.headers
    ).json()
    assert expense["title"] == detail["merchant"] == "Ferretería Ochoa"
    assert expense["media_type"] == "image/png"
    assert expense["dgii_606"] == detail["dgii_606"] is not None
    assert (expense["amount"], expense["currency"], expense["date"]) == (
        "1180.00",
        "DOP",
        "2026-09-03",
    )
    assert (expense["receipt_id"], expense["draft_id"], expense["label"]) == (
        bought["id"],
        bought["draft_id"],
        None,
    )

    [caja] = _groups(web, "caja")["accounts"]["rows"]
    assert (caja["id"], caja["title"], caja["currency"]) == (
        account,
        "PRÁCTICA caja",
        "DOP",
    )


def test_grouped_documents_use_the_stored_type_not_the_file_name(web) -> None:  # noqa: ANN001, F811
    pdf = (
        Path(__file__).parent / "document_extraction_fixtures/statement-dop.pdf"
    ).read_bytes()
    image = (
        Path(__file__).parent / "synthetic_ingestion/samples/receipt.png"
    ).read_bytes()
    expected = {}
    for content, media_type, filename in (
        (pdf, "application/pdf", "formato-alondra.png"),
        (image, "image/png", "formato-alondra.pdf"),
    ):
        uploaded = web.client.post(
            f"{API}/business/receipts",
            content=content,
            headers={
                **_headers(web),
                "Content-Type": media_type,
                "X-Document-Filename": filename,
            },
        )
        assert uploaded.status_code == 200, uploaded.text
        expected[uploaded.json()["id"]] = media_type
    rows = _groups(web, "alondra")["documents"]["rows"]
    assert {row["id"]: row["media_type"] for row in rows} == expected

    missing = next(iter(expected))
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_document_extractions "
            "set draft = jsonb_set(draft, '{source_available}', 'false') "
            "where connection_id = %s",
            (missing,),
        )
    rows = _groups(web, "alondra")["documents"]["rows"]
    assert {row["id"]: row["media_type"] for row in rows} == {**expected, missing: None}


def test_a_word_under_three_letters_finds_nothing(web) -> None:  # noqa: ANN001, F811
    _upload(web, SUPPLIER_RNC)
    assert _groups(web, "do") == {}
    assert _groups(web, "doc")["documents"]["total"] == 1


def test_search_covers_only_the_business_it_is_asked_in(web) -> None:  # noqa: ANN001, F811
    _account(web)
    refused = _search(web, "caja", {**web.bob.headers, GRANT: str(uuid4())})
    denied_matches = web.client.get(
        f"{API}/business/search/matches",
        params={"q": "caja", "list": "registros"},
        headers={**web.bob.headers, GRANT: str(uuid4())},
    )
    assert denied_matches.status_code == 403, denied_matches.text
    assert denied_matches.json()["code"] == "business_grant_not_live"
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "business_grant_not_live"
    started = web.client.post(
        f"{API}/business/space", json={"name": "Otra"}, headers=web.bob.headers
    )
    assert started.status_code == 201, started.text
    own = _search(web, "caja", web.bob.headers)
    assert own.status_code == 200, own.text
    assert own.json() == {"groups": []}


def test_a_note_match_shows_its_words_at_their_place_in_the_note(web) -> None:  # noqa: ANN001, F811
    receipt = _upload(web, SUPPLIER_RNC)
    # «Café» with its accent as a character of its own, before the words found.
    note = "Café de José: pagó Ramón a la señora Peña,  en efectivo"
    _note(web, receipt["draft_id"], note)

    [row] = _groups(web, "ramon PENA")["documents"]["rows"]
    snippet = row["note_snippet"]
    assert snippet["text"] == note
    assert [note[span["start"] : span["end"]] for span in snippet["highlights"]] == [
        "Ramón",
        "Peña",
    ]
    [row] = _groups(web, "café")["documents"]["rows"]
    [span] = row["note_snippet"]["highlights"]
    assert note[span["start"] : span["end"]] == "Café"
    [row] = _groups(web, "peña, en")["documents"]["rows"]
    [span] = row["note_snippet"]["highlights"]
    assert note[span["start"] : span["end"]] == "Peña,  en"
    [row] = _groups(web, "documento")["documents"]["rows"]
    assert row["note_snippet"] is None


def test_typed_note_words_never_appear(web, typed_notes_on) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    account = _account(web)
    captured = _capture(web, {"text": "Compré tornillos zafiro por 450"})
    assert captured.status_code == 200, captured.text
    draft = captured.json()["draft_id"]
    assert _groups(web, "zafiro") == {}
    assert _list_matches(web, "zafiro", "bandeja") == {
        "documents": [],
        "email_deliveries": [],
    }

    reviewed = _review(
        web,
        draft,
        {
            "facts": {
                **_facts("expense", "450.00", "2026-09-04", account),
                "counterparty": {"state": "known", "value": "Tornillería Duarte"},
            },
            "dgii": PURCHASE_606,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(web, draft, "record_expense")
    assert _groups(web, "zafiro") == {}
    assert _groups(web, "tornillos") == {}
    [record] = _groups(web, "duarte")["expenses"]["rows"]
    assert (record["title"], record["note_snippet"], record["media_type"]) == (
        "Tornillería Duarte",
        None,
        None,
    )


def test_a_label_that_moves_with_the_clock_shows_with_no_write(web) -> None:  # noqa: ANN001, F811
    receipt = _upload(web, SUPPLIER_RNC)
    settled = _label(web, receipt["id"])
    assert settled not in (None, "reading")
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_source_connections"
            " set lease_until = clock_timestamp() + interval '3 seconds' where id = %s",
            (receipt["id"],),
        )
        row = db.execute(
            "select * from public.business_search_index where record_id = %s",
            (receipt["id"],),
        ).fetchall()
    [reading] = _groups(web, "documento")["documents"]["rows"]
    assert reading["label"] == "reading"
    time.sleep(3.5)
    [read] = _groups(web, "documento")["documents"]["rows"]
    assert read["label"] == settled
    with psycopg.connect(shared.DSN) as db:
        assert (
            db.execute(
                "select * from public.business_search_index where record_id = %s",
                (receipt["id"],),
            ).fetchall()
            == row
        )


def test_statements_stay_the_same_as_the_matches_grow(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    account = _account(web)
    _bought(web, account, "Ferretería Ochoa")
    _note(web, _upload(web, SUPPLIER_RNC)["draft_id"], "documento de la caja chica")
    first = [_upload(web, SUPPLIER_RNC) for _ in range(4)][0]

    def counted() -> tuple[int, int]:
        _groups(web, "documento")
        with _statements() as sent:
            groups = _groups(web, "documento")
        return groups["documents"]["total"], len(sent)

    few, at_few = counted()
    _clone_documents(first["id"], 495)
    many, at_many = counted()
    assert (few, many) == (5, 500)
    assert at_many == at_few, (at_few, at_many)


def test_the_web_s_lists_answer_as_before(web) -> None:  # noqa: ANN001, F811
    """The web asks with ``limit`` and pages with ``kind`` and ``cursor``
    until it moves to groups; those asks still answer with the lists."""

    for _ in range(2):
        _upload(web, SUPPLIER_RNC)
    lists = web.client.get(
        f"{API}/business/search",
        params={"q": "documento", "limit": 1},
        headers=web.alice.headers,
    )
    assert lists.status_code == 200, lists.text
    body = lists.json()
    assert set(body) == {
        "expenses",
        "ventas",
        "receipts",
        "accounts",
        "email_deliveries",
        "email_senders",
        "next_cursors",
    }
    assert len(body["receipts"]) == 1 and body["next_cursors"]["receipts"]
    more = web.client.get(
        f"{API}/business/search",
        params={
            "q": "documento",
            "limit": 1,
            "kind": "receipts",
            "cursor": body["next_cursors"]["receipts"],
        },
        headers=web.alice.headers,
    )
    assert more.status_code == 200, more.text
    assert len(more.json()["receipts"]) == 1


def test_rows_read_stay_the_same_as_the_business_grows(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    _note(web, _upload(web, SUPPLIER_RNC)["draft_id"], "zanahoria del mercado")

    def read() -> list[tuple[int, object]]:
        _groups(web, "zanahoria")
        with _rows_read() as read:
            groups = _groups(web, "zanahoria")
        assert list(groups) == ["documents"]
        return read

    before = read()
    for number in range(2, 12):
        _number(_upload(web, SUPPLIER_RNC)["draft_id"], number)
    after = read()
    grew = [
        (count, query)
        for (count, query), (was, _) in zip(after, before, strict=True)
        if count != was
    ]
    assert grew == [], grew


def _list_matches(world, q: str, place: str) -> dict:  # noqa: ANN001
    response = world.client.get(
        f"{API}/business/search/matches",
        params={"q": q, "list": place},
        headers=_headers(world),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_bandeja_matching_ids_include_every_index_match(web) -> None:  # noqa: ANN001, F811
    waiting = [_upload(web, SUPPLIER_RNC, total="3450.00") for _ in range(6)]
    for receipt in waiting:
        _note(web, receipt["draft_id"], "Café de comparación")
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_import_events set resolution = jsonb_set("
            "resolution, '{business,facts,fiscal,ecf}', jsonb_set("
            "resolution #> '{business,facts,fiscal,ncf}', '{value}', to_jsonb(%s::text)))"
            " where id = any(%s::uuid[])",
            ("E310000000001", [receipt["draft_id"] for receipt in waiting]),
        )
    listed = web.client.get(
        f"{API}/business/receipts", params={"view": "all"}, headers=_headers(web)
    ).json()["items"]
    for q in (
        "3450",
        SUPPLIER_RNC,
        "B0100000001",
        "E310000000001",
        "comparacion",
        "cafe",
    ):
        group = _groups(web, q)["documents"]
        ids = set(_list_matches(web, q, "bandeja")["documents"])
        visible = {item["id"] for item in listed if item["id"] in ids}
        assert len(visible) == len(ids) == group["total"] == 6
        assert {row["id"] for row in group["rows"]} <= visible


@pytest.mark.parametrize(
    ("family", "kind"), [("purchase", "expenses"), ("sale", "ventas")]
)
def test_registros_matching_ids_and_report_use_the_same_amount_match(
    web,  # noqa: ANN001, F811
    family: str,
    kind: str,
    typed_notes_on: None,
) -> None:
    _own_rnc(web)
    account = _account(web)
    if family == "purchase":
        draft = _bought(web, account, "Ferretería Comparación")["draft_id"]
        amount = "1180"
    else:
        captured = _capture(web, {"text": "Vendí 2,360 a Ferretería Comparación"})
        assert captured.status_code == 200, captured.text
        draft = captured.json()["draft_id"]
        retyped = _review(web, draft, {"document_type": "venta"})
        assert retyped.status_code == 200, retyped.text
        reviewed = _review(
            web,
            draft,
            {
                "facts": {
                    **_facts("income", "2360.00", "2026-09-16", account),
                    "counterparty": {"state": "known", "value": "Ferretería Comparación"},
                },
                "dgii": SALE_607,
            },
        )
        assert reviewed.status_code == 200, reviewed.text
        _approve(web, draft, "record_income")
        amount = "2360"
    _note(web, draft, "Café como observación")
    for q in (amount, "ferreteria", "observacion", "cafe", "ferreteria " * 28):
        group = _groups(web, q)[kind]
        ids = set(_list_matches(web, q, "registros")[kind])
        request = {"filters": {"q": q, "record_families": [family]}}
        report = web.client.post(
            f"{API}/business/reports/query",
            headers=_headers(web),
            json=request,
        )
        assert report.status_code == 200, report.text
        assert report.json()["matching_count"] == len(ids) == group["total"] == 1
        assert report.json()["items"][0]["draft_id"] == draft
        assert ids == set(report.json()["items"][0]["linked_activity_ids"])
    preview = web.client.post(
        f"{API}/business/reports/export/preview",
        headers=_headers(web),
        json={"report": {"filters": {"q": amount, "record_families": [family]}}},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["table"]["current"]["record_count"] == 1


def test_lists_keep_each_match_while_the_palette_deduplicates_the_document(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    receipt = _bought(web, _account(web), "Ferretería Comparación")
    listed = web.client.get(
        f"{API}/business/receipts", params={"view": "all"}, headers=_headers(web)
    )
    assert listed.status_code == 200, listed.text
    [accepted] = [item for item in listed.json()["items"] if item["id"] == receipt["id"]]
    assert accepted["status"] == "confirmed"
    for query in ("1180", "comparacion"):
        groups = _groups(web, query)
        assert "documents" not in groups
        assert groups["expenses"]["total"] == 1
        [expense] = groups["expenses"]["rows"]
        assert expense["receipt_id"] == receipt["id"]
        assert _list_matches(web, query, "bandeja")["documents"] == [receipt["id"]]
        assert _list_matches(web, query, "registros")["expenses"] == [expense["id"]]


def test_bandeja_palette_keeps_a_document_when_its_record_is_outside_scope(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    receipt = _bought(web, _account(web), "Ferretería Comparación")
    answer = web.client.get(
        f"{API}/business/search",
        params={"q": "comparacion", "scope": "bandeja"},
        headers=_headers(web),
    )
    assert answer.status_code == 200, answer.text
    groups = {group["kind"]: group for group in answer.json()["groups"]}
    assert set(groups) == {"documents"}
    assert groups["documents"]["total"] == 1
    assert [row["id"] for row in groups["documents"]["rows"]] == [receipt["id"]]
