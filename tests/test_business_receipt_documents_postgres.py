"""One stored read becomes ordinary receipt drafts, over the Business API."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from argus.domain.ingestion.documents.models import ExtractionBatch
from faker import Faker
from psycopg import Connection
from psycopg.types.json import Jsonb

from tests import test_business_listos_postgres as inbox
from tests.business.receipt_stub import receipt_date, receipt_day
from tests.test_business_receipt_parts_postgres import _dossier

pytestmark = inbox.pytestmark
people = inbox.people
rig = inbox.rig
SWITCH = "CUADRAO_BUSINESS_RECEIPT_DOCUMENTS_ENABLED"


@pytest.fixture
def feature(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SWITCH, "true")


def _create(world, parent: str, version: int, indexes: list[int], *, key=None, headers=None):
    return world.client.post(
        f"{inbox.API}/business/drafts/{parent}/create-documents",
        json={"version": version, "document_indexes": indexes},
        headers={**(headers or world.alice.headers), "Idempotency-Key": key or str(uuid4())},
    )


def _stub_receipts(world, monkeypatch: pytest.MonkeyPatch, documents: list[dict]) -> None:
    old = world.stub.extract

    async def extract(**request) -> ExtractionBatch:
        ordinary = await old(**request)
        stored = ordinary.model_dump(mode="json")
        return ExtractionBatch.model_validate({
            **stored, "receipt_count": len(documents), "receipt_documents": documents,
        })

    monkeypatch.setattr(world.stub, "extract", extract)


def _source(
    world, monkeypatch, faker: Faker, *, last_area=True, first_merchant: str | None = None,
    document_type: str | None = None, issued_days: tuple[int, int, int] = (0, 0, 0),
) -> tuple[str, str, list[str]]:
    names = [first_merchant or faker.company(), faker.company(), faker.company()]
    documents = [
        {
            "page": 1, "direction": "outflow", "kind_hint": "expense",
            "area": {"left": 0.1, "top": index/4, "right": 0.8, "bottom": (index+1)/4},
            "receipt": {
                "merchant": name,
                "occurred_on": (receipt_day() + timedelta(days=issued_days[index])).isoformat(),
                "total": f"{(index+1)*100}.00",
                "currency": "DOP",
                "rnc": inbox.SUPPLIER,
                "ncf": f"B01000000{index+50}",
                "itbis": "9.00",
            },
        }
        for index, name in enumerate(names)
    ]
    if not last_area:
        documents[-1]["area"] = None
    _stub_receipts(world, monkeypatch, documents)
    inbox._set_read(world, 47, {})
    headers = {
        **world.alice.headers, "Content-Type": "image/png",
        "Idempotency-Key": str(uuid4()), "X-Document-Filename": "recibo.png",
    }
    if document_type is not None:
        headers["X-Document-Type"] = document_type
    uploaded = world.client.post(
        f"{inbox.API}/business/receipts", content=inbox.RECEIPT, headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    receipt = uploaded.json()["id"]
    return receipt, inbox._named_draft(world, receipt), names


def _bandeja(world) -> list[dict]:
    return inbox._get(world, "/business/receipts", view="all")["items"]


@pytest.mark.usefixtures("feature")
def test_parent_has_no_fiscal_facts_and_selected_children_replace_its_row(
    rig, monkeypatch, faker: Faker
):
    receipt, parent, names = _source(rig, monkeypatch, faker)
    shown = _dossier(rig, parent)
    assert shown["document_list"]["create_available"] is True
    assert [row["merchant"] for row in shown["document_list"]["documents"]] == names
    assert shown["facts"]["amount"]["value"] is None
    assert shown["approval_available"] is False
    assert shown["delete_available"] is True
    assert not [
        key for key, value in shown.items()
        if key.endswith(("_available", "_editable")) and value and key != "delete_available"
    ]
    before = _bandeja(rig)
    assert [(row["id"], row["bandeja_group"]["reason"]) for row in before] == [
        (receipt, "several_purchases")
    ]
    assert before[0].get("personal_editable", False) is False
    assert "source_receipt_id" not in before[0]
    arrived = before[0]["received_at"]
    made = _create(rig, parent, shown["version"], [3, 1])
    assert made.status_code == 200, made.text
    third, first = made.json()["draft_ids"]
    updated = _dossier(rig, parent)
    assert updated["document_list"]["converted"] is True
    assert updated["delete_available"] is False
    assert updated["document_list"]["create_available"] is True
    original = inbox._get(rig, f"/business/receipts/{receipt}")
    assert original["draft_id"] == parent
    assert (original["status"], original["attention"], original["bandeja_group"]) == (None, None, None)
    assert original["error_code"] is None
    assert not [
        key for key, value in original.items()
        if key.endswith(("_available", "_editable")) and value
    ]
    assert [entry["draft_id"] for entry in updated["document_list"]["documents"]] == [
        first, None, third,
    ]
    rows = _bandeja(rig)
    assert {row["id"] for row in rows} == {first, third}
    assert {row["source_receipt_id"] for row in rows} == {receipt}
    assert {row["received_at"] for row in rows} == {arrived}
    first_doc = _dossier(rig, first)
    assert first_doc["facts"]["counterparty"]["value"] == names[0]
    assert Decimal(first_doc["facts"]["amount"]["value"]) == Decimal("100")
    assert first_doc["facts"]["fiscal"]["ncf"]["value"] == "B0100000050"
    assert first_doc["document_origin"]["parent_draft_id"] == parent
    assert first_doc["document_origin"]["siblings"] == [{
        "draft_id": third, "name": names[2], "page": 1,
        "area": {"left": 0.1, "top": 0.5, "right": 0.8, "bottom": 0.75},
    }]
    assert rig.stub.calls == [receipt]
    later = _create(rig, parent, updated["version"], [2])
    assert later.status_code == 200, later.text
    [second] = later.json()["draft_ids"]
    siblings = _dossier(rig, first)["document_origin"]["siblings"]
    assert [s["draft_id"] for s in siblings] == [second, third]
    assert rig.stub.calls == [receipt]


@pytest.mark.usefixtures("feature")
def test_sibling_outline_names_follow_the_sibling_current_merchant(rig, monkeypatch, faker):
    _, parent, names = _source(rig, monkeypatch, faker)
    made = _create(rig, parent, _dossier(rig, parent)["version"], [1, 3])
    assert made.status_code == 200, made.text
    first, third = made.json()["draft_ids"]
    [before] = _dossier(rig, first)["document_origin"]["siblings"]
    assert (before["draft_id"], before["name"]) == (third, names[2])
    corrected = f"{names[2]} corregido"
    inbox._review(
        rig, {"draft_id": third, "version": _dossier(rig, third)["version"]},
        {"facts": {"counterparty": {"state": "known", "value": corrected}}},
    )
    assert _dossier(rig, third)["facts"]["counterparty"]["value"] == corrected
    assert _dossier(rig, first)["document_origin"]["siblings"] == [{**before, "name": corrected}]


@pytest.mark.usefixtures("feature")
def test_same_arrival_siblings_keep_scan_order_in_bandeja_parent_and_search(rig, monkeypatch, faker):
    unrelated = []
    for days in (0, -2, -4):
        unrelated.append(inbox._read(rig, {
            "merchant": f"Recibo suelto {days}",
            "occurred_on": (receipt_day() + timedelta(days=days)).isoformat(),
        }))
    receipt, parent, _ = _source(rig, monkeypatch, faker, issued_days=(-5, -3, -1))
    made = _create(rig, parent, _dossier(rig, parent)["version"], [3, 1, 2])
    assert made.status_code == 200, made.text
    third, first, second = made.json()["draft_ids"]
    scan_order = [first, second, third]

    parent_list = _dossier(rig, parent)["document_list"]["documents"]
    assert [row["draft_id"] for row in parent_list] == scan_order
    rows = [row for row in _bandeja(rig) if row.get("source_receipt_id") == receipt]
    assert [row["id"] for row in rows] == scan_order
    assert len({row["received_at"] for row in rows}) == 1

    def search(**scope):
        return {group["kind"]: group for group in inbox._get(
            rig, "/business/search", q="recibo", **scope,
        )["groups"]}

    # The first and last sibling would be reversed by issue date. The first
    # sibling would even miss the cap. Unrelated results keep their places.
    scoped = search(scope="bandeja")["documents"]
    assert scoped["total"] == 6
    assert [row["id"] for row in scoped["rows"]] == [
        unrelated[0], first, unrelated[1], second, unrelated[2],
    ]
    assert [row["id"] for row in search()["documents"]["rows"]] == [
        row["id"] for row in scoped["rows"]
    ]

    for draft in (third, first):
        accepted = inbox._approve_alone(
            rig, {"draft_id": draft, "version": _dossier(rig, draft)["version"]},
        )
        assert accepted.status_code == 200, accepted.text
    assert [row["draft_id"] for row in search()["expenses"]["rows"]] == [first, third]


@pytest.mark.usefixtures("feature")
def test_named_sale_at_upload_reaches_every_created_document_without_header_facts(
    rig, monkeypatch, faker,
):
    assert inbox._get(rig, "/business/fiscal-profile")["tax_id"] is None
    receipt, parent, _ = _source(rig, monkeypatch, faker, document_type="venta")

    made = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert made.status_code == 200, made.text
    children = [_dossier(rig, draft) for draft in made.json()["draft_ids"]]
    assert [(child["document_type"], child["document_type_detected"]) for child in children] == [
        ("venta", False), ("venta", False),
    ]
    assert [child["facts"]["kind"]["value"] for child in children] == ["income", "income"]
    assert [Decimal(child["facts"]["amount"]["value"]) for child in children] == [100, 200]
    assert [child["facts"]["fiscal"]["ncf"]["value"] for child in children] == [
        "B0100000050", "B0100000051",
    ]
    assert rig.stub.calls == [receipt]


@pytest.mark.usefixtures("feature")
def test_create_replay_and_another_key_racing_never_create_twice(
    rig, monkeypatch, faker: Faker
):
    _, parent, _ = _source(rig, monkeypatch, faker)
    version = _dossier(rig, parent)["version"]
    keys = (str(uuid4()), str(uuid4()))
    together = Barrier(2, timeout=8)

    def create_at_once(key):
        together.wait()
        return _create(rig, parent, version, [1], key=key)

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(create_at_once, key) for key in keys]
        answers = [future.result(timeout=15) for future in futures]
    assert sorted(r.status_code for r in answers) == [200, 409]
    winning_key, winner = next(
        (key, answer)
        for key, answer in zip(keys, answers, strict=True)
        if answer.status_code == 200
    )
    replayed = _create(rig, parent, version, [1], key=winning_key)
    assert replayed.status_code == 200
    assert replayed.json() == winner.json()
    current = _dossier(rig, parent)["version"]
    occupied = _create(rig, parent, current, [1])
    assert occupied.status_code == 422, occupied.text
    assert len(_bandeja(rig)) == 1


@pytest.mark.usefixtures("feature")
@pytest.mark.parametrize("table", ["business_receipt_documents", "business_receipt_document_read_states"])
def test_receipt_document_tables_have_rls_and_no_direct_client_grants(
    rig, monkeypatch, faker: Faker, table: str
):
    _, parent, _ = _source(rig, monkeypatch, faker)
    assert _create(rig, parent, _dossier(rig, parent)["version"], [1]).status_code == 200
    name = "public." + table
    with Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select relrowsecurity from pg_class where oid=%s::regclass", (name,)
        ).fetchone() == (True,)
        for role in ("anon", "authenticated"):
            for privilege in ("select", "insert", "update", "delete"):
                assert db.execute(
                    "select has_table_privilege(%s, %s, %s)",
                    (role, name, privilege),
                ).fetchone() == (False,)


@pytest.mark.usefixtures("feature")
def test_an_old_read_is_not_a_parent(rig):
    receipt = inbox._read(rig)
    parent = inbox._named_draft(rig, receipt)
    shown = _dossier(rig, parent)
    assert shown.get("document_list") is None
    assert "source_receipt_id" not in inbox._row(rig, receipt)
    assert _create(rig, parent, shown["version"], [1]).status_code == 404



@pytest.mark.usefixtures("feature")
def test_legacy_multi_purchase_draft_waits_for_review_without_a_create_action(rig):
    receipt = inbox._read(rig)
    draft = inbox._named_draft(rig, receipt)
    purchases = [
        {"index": 1, "amount": "100.00"},
        {"index": 2, "amount": "70.00"},
    ]
    with Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "update public.financial_import_events"
            " set resolution=jsonb_set(resolution,'{business,read_purchases}',%s)"
            " where id=%s",
            (Jsonb(purchases), draft),
        )
    detail = _dossier(rig, draft)
    assert detail.get("document_list") is None
    assert len(detail["read_purchases"]) == detail["unrecorded_purchases"] == 2
    assert inbox._group(rig, receipt) == ("attention", "check_details")
    assert detail["bandeja_group"]["reason"] == "check_details"
    assert _create(rig, draft, detail["version"], [1]).status_code == 404
    attempted = inbox._approve_many(rig, [{"draft_id": draft, "version": detail["version"]}])
    assert inbox._results(attempted) == [("refused", "not_listo")]


def test_stored_document_count_does_not_change_the_dossier_or_bandeja_with_receipt_documents_off(
    rig, monkeypatch, faker,
):
    monkeypatch.delenv(SWITCH, raising=False)
    ordinary = inbox._read(rig)
    receipt, draft, _ = _source(rig, monkeypatch, faker)
    dossier = _dossier(rig, draft)
    assert dossier.get("document_list") is None and dossier.get("document_origin") is None
    row = inbox._row(rig, receipt)
    standard = inbox._row(rig, ordinary)
    assert row["status"] == standard["status"] != "needs_attention"
    assert row["bandeja_group"]["group"] == standard["bandeja_group"]["group"]
    assert row["bandeja_group"]["reason"] == standard["bandeja_group"]["reason"]
    assert {item["id"] for item in _bandeja(rig)} == {ordinary, receipt}


def _change(world, draft, action):
    return world.client.post(
        f"{inbox.API}/business/drafts/{draft}/{action}",
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )


@pytest.mark.usefixtures("feature")
def test_deleting_and_restoring_a_child_only_changes_that_child(rig, monkeypatch, faker):
    receipt, parent, _ = _source(rig, monkeypatch, faker)
    selected = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert selected.status_code == 200, selected.text
    first, second = selected.json()["draft_ids"]
    second_before = _dossier(rig, second)
    deleted = _change(rig, first, "delete")
    assert deleted.status_code == 200, deleted.text
    assert _dossier(rig, first)["deleted"] is not None
    rows = {row["id"]: row for row in _bandeja(rig)}
    assert rows[first]["deleted"] is not None
    assert rows[second]["deleted"] is None
    assert rows[first]["source_receipt_id"] == rows[second]["source_receipt_id"] == receipt
    assert _dossier(rig, second) == {
        **second_before, "document_origin": {**second_before["document_origin"], "siblings": []},
    }
    assert _dossier(rig, parent)["deleted"] is None
    assert _create(rig, parent, _dossier(rig, parent)["version"], [1]).status_code == 422
    assert _change(rig, first, "restore").status_code == 200
    assert _dossier(rig, first)["deleted"] is None
    assert _dossier(rig, second) == second_before
    assert inbox._get(rig, f"/business/receipts/{receipt}")["id"] == receipt


@pytest.mark.usefixtures("feature")
def test_parent_list_and_bandeja_clear_duplicate_warning_when_the_earlier_record_is_deleted(
    rig, monkeypatch, faker,
):
    merchant = faker.company()
    inbox._set_read(rig, 88, {
        "merchant": merchant, "occurred_on": receipt_date(), "total": "100.00",
        "currency": "DOP", "rnc": inbox.SUPPLIER, "ncf": "B0100000050",
    })
    rig.stub.rows[0]["amount"] = "100.00"
    previous_receipt = inbox._upload(rig, inbox.RECEIPT + b"repeat comprobante").json()["id"]
    previous = inbox._named_draft(rig, previous_receipt)
    prior = _dossier(rig, previous)
    assert prior["facts"]["fiscal"]["ncf"]["value"] == "B0100000050"
    assert prior["facts"]["fiscal"]["rnc"]["value"] == inbox.SUPPLIER
    assert prior["facts"]["occurred_on"]["value"] == receipt_date()
    _, parent, _ = _source(rig, monkeypatch, faker, first_merchant=merchant)
    made = _create(rig, parent, _dossier(rig, parent)["version"], [1])
    assert made.status_code == 200, made.text
    [child] = made.json()["draft_ids"]

    def groups():
        current = _dossier(rig, parent)["document_list"]["documents"][0]["bandeja_group"]
        bandeja = inbox._row(rig, child)["bandeja_group"]
        return current, {key: bandeja[key] for key in ("group", "reason", "label")}

    before, row = groups()
    assert before == row and row["reason"] == "duplicate"
    assert {item["draft_id"] for item in _dossier(rig, child)["duplicate_candidates"]} == {previous}
    assert _change(rig, previous, "delete").status_code == 200
    after, row = groups()
    assert after == row and row["reason"] != "duplicate"


@pytest.mark.usefixtures("feature", "receipt_parts_on")
def test_parent_and_bandeja_show_the_same_child_while_its_part_is_read(
    rig, monkeypatch, faker,
):
    import asyncio

    from tests import document_reads_support as reads
    from tests.test_business_receipt_parts_postgres import _add

    _, parent, _ = _source(rig, monkeypatch, faker)
    version = _dossier(rig, parent)["version"]
    made = _create(rig, parent, version, [1])
    assert made.status_code == 200, made.text
    [child] = made.json()["draft_ids"]
    pending = []
    normal_read = reads.read_receipt

    async def remember(*args):
        pending.append(args)

    inbox._set_read(rig, 89, {})
    with monkeypatch.context() as paused:
        paused.setattr(reads, "read_receipt", remember)
        answer = _add(rig, child, inbox.RECEIPT + b"synthetic part still reading")
        assert answer.status_code == 200, answer.text
    [arguments] = pending

    def standings():
        on_parent = _dossier(rig, parent)["document_list"]["documents"][0]["bandeja_group"]
        on_list = inbox._row(rig, child)["bandeja_group"]
        return on_parent, {key: on_list[key] for key in ("group", "reason", "label")}

    reading = {"group": "reading", "reason": "reading", "label": "reading"}
    assert standings() == (reading, reading)
    asyncio.run(normal_read(*arguments))
    on_parent, on_list = standings()
    assert on_parent == on_list and on_list["group"] != "reading"


@pytest.mark.usefixtures("feature")
def test_restoring_either_child_recovers_the_hidden_parent_before_purge(
    rig, monkeypatch, faker
):
    receipt, parent, _ = _source(rig, monkeypatch, faker)
    result = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert result.status_code == 200, result.text
    first, last = result.json()["draft_ids"]
    assert _change(rig, first, "delete").status_code == 200
    assert _change(rig, last, "delete").status_code == 200
    assert _dossier(rig, parent)["deleted"] is not None
    assert _change(rig, parent, "restore").status_code == 422
    for child in (first, last):
        assert _change(rig, child, "restore").status_code == 200
        assert _dossier(rig, parent)["deleted"] is None
        assert _change(rig, child, "delete").status_code == 200
        assert _dossier(rig, parent)["deleted"] is not None
    assert _change(rig, last, "restore").status_code == 200
    assert _change(rig, first, "purge").status_code == 200
    assert _dossier(rig, parent)["document_list"]["documents"][0]["draft_id"] is None
    assert _change(rig, last, "delete").status_code == 200
    assert _change(rig, last, "purge").status_code == 200
    for gone in (parent, last):
        result = rig.client.get(
            f"{inbox.API}/business/drafts/{gone}/dossier", headers=rig.alice.headers,
        )
        assert result.status_code == 404, result.text
    result = rig.client.get(
        f"{inbox.API}/business/receipts/{receipt}", headers=rig.alice.headers,
    )
    assert result.status_code == 404, result.text


@pytest.mark.usefixtures("feature")
def test_conversion_activity_names_the_parent_and_only_the_created_count(
    rig, monkeypatch, faker
):
    _, parent, _ = _source(rig, monkeypatch, faker)
    result = _create(rig, parent, _dossier(rig, parent)["version"], [3, 1])
    assert result.status_code == 200, result.text
    result = _create(rig, parent, _dossier(rig, parent)["version"], [2])
    assert result.status_code == 200, result.text
    events = [item for item in inbox._get(rig, "/business/activity")["items"]
              if item["action"] == "create_receipt_documents"]
    assert [(event["object"]["id"], event["count"]) for event in events] == [
        (parent, 1), (parent, 2),
    ]


@pytest.mark.usefixtures("feature")
def test_search_keeps_the_file_and_opens_each_document_by_its_draft(rig, monkeypatch, faker):
    receipt, parent, _ = _source(rig, monkeypatch, faker)
    result = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert result.status_code == 200, result.text
    first, _ = result.json()["draft_ids"]
    ncf = "B0100000050"
    hits = inbox._get(rig, "/business/search", q=ncf)["groups"]
    [child] = [row for group in hits for row in group["rows"] if row["id"] == first]
    assert child["draft_id"] == first and child["receipt_id"] is None
    filename = _dossier(rig, parent)["origin"]["filename"]
    results = inbox._get(rig, "/business/search", q=filename)["groups"]
    [original] = [row for group in results for row in group["rows"] if row["id"] == receipt]
    assert original["draft_id"] == parent
    assert original["label"] is None
    scoped = inbox._get(rig, "/business/search", q=filename, scope="bandeja")["groups"]
    assert receipt not in {row["id"] for group in scoped for row in group["rows"]}


@pytest.mark.usefixtures("feature", "receipt_parts_on")
def test_an_area_enables_add_part_and_a_page_only_child_cannot_send_its_neighbors(
    rig, monkeypatch, faker
):
    from tests.test_business_receipt_parts_postgres import _add

    receipt, parent, _ = _source(rig, monkeypatch, faker, last_area=False)
    result = _create(rig, parent, _dossier(rig, parent)["version"], [1, 3])
    assert result.status_code == 200, result.text
    area, no_area = result.json()["draft_ids"]
    [sibling] = _dossier(rig, area)["document_origin"]["siblings"]
    assert (sibling["draft_id"], sibling["page"], sibling["area"]) == (no_area, 1, None)
    assert _dossier(rig, no_area)["document_origin"]["area"] is None
    assert _dossier(rig, no_area)["original_connection_id"] == receipt
    assert not _dossier(rig, no_area)["add_part_available"]
    refusal = _add(rig, no_area, inbox.RECEIPT + b"not read")
    assert refusal.status_code == 422, refusal.text
    assert rig.stub.calls == [receipt]
    assert _dossier(rig, area)["add_part_available"]



def test_the_base_seen_writer_runs_unchanged_after_the_receipt_documents_migration(rig):
    receipt = inbox._read(rig)
    with Connection.connect(inbox.shared.DSN) as db:
        for cursor in ("0" * 64, "1" * 64):
            # This is the base's upsert, not the implementation being tested.
            db.execute(
                "insert into public.business_receipt_read_states"
                "(space_id,person_id,connection_id,completion_cursor) values (%s,%s,%s,%s)"
                " on conflict (space_id,person_id,connection_id)"
                " do update set completion_cursor=excluded.completion_cursor,seen_at=clock_timestamp()",
                (rig.alice.space_id, rig.alice.id, receipt, cursor),
            )
        assert db.execute(
            "select completion_cursor from public.business_receipt_read_states"
            " where space_id=%s and person_id=%s and connection_id=%s",
            (rig.alice.space_id, rig.alice.id, receipt),
        ).fetchall() == [("1" * 64,)]


@pytest.mark.usefixtures("feature")
def test_each_child_has_an_independent_seen_mark(rig, monkeypatch, faker):
    receipt, parent, _ = _source(rig, monkeypatch, faker)
    result = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert result.status_code == 200, result.text
    first, second = result.json()["draft_ids"]
    before = {row["id"]: row["activity"] for row in _bandeja(rig)}
    assert before[first]["completion_cursor"] is not None
    url = f"{inbox.API}/business/receipts?view=all"
    before_mark = rig.client.get(url, headers=rig.alice.headers).headers["etag"]
    reply = rig.client.post(
        f"{inbox.API}/business/receipts/{first}/read",
        json={"completion_cursor": before[first]["completion_cursor"]},
        headers=rig.alice.headers,
    )
    assert reply.status_code == 200, reply.text
    after = {row["id"]: row["activity"] for row in _bandeja(rig)}
    assert before[first] != after[first]
    assert before[second] == after[second]
    checked = rig.client.get(url, headers={**rig.alice.headers, "If-None-Match": before_mark})
    assert checked.status_code == 200
    assert checked.headers["etag"] != before_mark
    with Connection.connect(inbox.shared.DSN) as db:
        assert db.execute(
            "select draft_id from public.business_receipt_document_read_states where space_id=%s",
            (rig.alice.space_id,),
        ).fetchall() == [(UUID(first),)]
        assert db.execute(
            "select person_id from public.business_receipt_read_states"
            " where space_id=%s and connection_id=%s",
            (rig.alice.space_id, receipt),
        ).fetchall() == []



@pytest.mark.usefixtures("feature", "receipt_parts_on")
def test_add_part_prepares_only_the_crop_and_keeps_siblings_through_separar(
    rig, monkeypatch, faker,
):
    from io import BytesIO

    from PIL import Image

    from tests.test_business_receipt_parts_postgres import _add, _separate

    reader = rig.stub.extract
    receipt, parent, _ = _source(rig, monkeypatch, faker)
    made = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert made.status_code == 200, made.text
    first, sibling = made.json()["draft_ids"]
    sibling_before = _dossier(rig, sibling)
    before = _dossier(rig, first)
    prepared = []

    async def second_read(**request):
        prepared.append(request["prepared"])
        return await reader(**request)

    monkeypatch.setattr(rig.stub, "extract", second_read)
    inbox._set_read(rig, 78, {})
    answer = _add(rig, first, inbox.RECEIPT + b"synthetic extra part")
    assert answer.status_code == 200, answer.text
    [pair] = prepared
    assert pair.pages == len(pair.images) == 2
    with Image.open(BytesIO(pair.images[0])) as image, Image.open(BytesIO(pair.images[1])) as added:
        assert image.width < added.width
        assert image.height < added.height
    assert rig.stub.calls[0] == receipt
    assert len(rig.stub.calls) == 2
    supplier = "FERRETERIA 78"
    assert _dossier(rig, first)["facts"]["counterparty"]["value"] == supplier
    origin = sibling_before["document_origin"]
    [outline] = origin["siblings"]
    assert outline["draft_id"] == first
    assert _dossier(rig, sibling) == {
        **sibling_before,
        "document_origin": {**origin, "siblings": [{**outline, "name": supplier}]},
    }
    separated = _separate(rig, first)
    assert separated.status_code == 200, separated.text
    assert _dossier(rig, first)["facts"] == before["facts"]
    assert _dossier(rig, sibling) == sibling_before



@pytest.mark.usefixtures("feature")
def test_parent_does_not_allow_personal_or_review(rig, monkeypatch, faker):
    _, parent, _ = _source(rig, monkeypatch, faker)
    dossier = _dossier(rig, parent)
    assert dossier["facts_editable"] is False
    assert dossier["note_edit_available"] is False
    for method, route, changes in (
        ("POST", "personal", {"personal": True}),
        ("PATCH", "review", {"document_type": "venta"}),
    ):
        answer = rig.client.request(
            method, f"{inbox.API}/business/drafts/{parent}/{route}",
            json={"version": dossier["version"], **changes},
            headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
        )
        assert answer.status_code in (409, 422), answer.text
    assert _dossier(rig, parent)["version"] == dossier["version"]


@pytest.mark.usefixtures("feature")
def test_viewer_reads_the_parent_and_children_but_cannot_create_or_delete(rig, monkeypatch, faker):
    from argus.api.business_spaces import business_access

    business_access().change_role(rig.alice.space_id, rig.alice.id, rig.grant_a, "viewer")
    grant = inbox._as(rig.bob, rig.grant_a)
    _, parent, names = _source(rig, monkeypatch, faker)
    read = _dossier(rig, parent, grant)
    assert [row["merchant"] for row in read["document_list"]["documents"]] == names
    assert read["delete_available"] is False
    assert read["document_list"]["create_available"] is False
    answer = _create(rig, parent, read["version"], [1], headers=grant)
    assert answer.status_code == 403, answer.text
    editor = inbox._as(rig.dave, rig.grant_d)
    editable = _dossier(rig, parent, editor)
    assert editable["document_list"]["create_available"] is True
    assert editable["delete_available"] is False
    made = _create(rig, parent, editable["version"], [1, 2], headers=editor)
    assert made.status_code == 200, made.text
    child, other = made.json()["draft_ids"]
    # Even an identical read on another upload in this Business has a different family.
    another = inbox._named_draft(rig, inbox._read(rig))
    created = _create(rig, another, _dossier(rig, another)["version"], [1])
    assert created.status_code == 200, created.text
    origin = _dossier(rig, child, grant)["document_origin"]
    assert origin["parent_draft_id"] == parent
    assert [s["draft_id"] for s in origin["siblings"]] == [other]
    deny = rig.client.get(f"{inbox.API}/business/drafts/{child}/dossier", headers=rig.bob.headers)
    assert deny.status_code == 404, deny.text
    monkeypatch.delenv(SWITCH)
    assert "document_origin" not in _dossier(rig, child, grant)
    assert all("source_receipt_id" not in row for row in _bandeja(rig))


@pytest.mark.usefixtures("feature")
def test_accepted_child_is_the_only_record_and_its_report_target_is_its_draft(
    rig, monkeypatch, faker
):
    _, parent, _ = _source(rig, monkeypatch, faker)
    assert inbox._approve_alone(
        rig, {"draft_id": parent, "version": _dossier(rig, parent)["version"]}
    ).status_code in (409, 422)
    selected = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert selected.status_code == 200, selected.text
    first, second = selected.json()["draft_ids"]
    approved = inbox._approve_alone(
        rig, {"draft_id": first, "version": _dossier(rig, first)["version"]}
    )
    assert approved.status_code == 200, approved.text

    def records():
        response = rig.client.post(
            f"{inbox.API}/business/reports/query", json={}, headers=rig.alice.headers,
        )
        assert response.status_code == 200, response.text
        return [(item["draft_id"], item["gross_amount"], item["linked_activity_ids"]) for item in response.json()["items"]]

    [stored] = records()
    assert stored[0] == first
    assert Decimal(stored[1]) == Decimal("100")
    detail = rig.client.get(
        f"{inbox.API}/business/expenses/{stored[2][0]}",
        headers=rig.alice.headers,
    )
    assert detail.status_code == 200, detail.text
    assert (detail.json()["draft_id"], detail.json()["receipt_id"]) == (first, None)
    from tests.tax_id_support import business_rnc
    from tests.test_business_fiscal_routes_postgres import dgii_file

    profile = inbox._get(rig, "/business/fiscal-profile")
    changed = rig.client.patch(
        f"{inbox.API}/business/fiscal-profile",
        json={
            "name": profile["name"],
            "previous_name": profile["name"],
            "tax_id": {"type": "rnc", "value": business_rnc()},
            "previous_tax_id": None,
        },
        headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
    )
    assert changed.status_code == 200, changed.text
    current = _dossier(rig, first)
    inbox._review(
        rig, {"draft_id": first, "version": current["version"]},
        {"purchase": {"category": "02", "payment_method": "01", "services_amount": "91.00"}},
    )
    before_606 = dgii_file(rig, "purchase")
    [line] = before_606
    assert line["NCF"] == "B0100000050"
    assert _change(rig, second, "delete").status_code == 200
    assert _change(rig, second, "restore").status_code == 200
    assert records() == [stored]
    assert dgii_file(rig, "purchase") == before_606
    assert _change(rig, first, "delete").status_code == 200
    assert records() == []
    assert _change(rig, first, "restore").status_code == 200
    assert records() == [stored]


@pytest.mark.usefixtures("feature")
def test_two_equal_receipts_in_one_file_are_marked_as_possible_duplicates(
    rig, monkeypatch, faker
):
    merchant = faker.company()
    fields = {
        "merchant": merchant, "occurred_on": receipt_date(), "total": "80.00",
        "currency": "DOP", "rnc": inbox.SUPPLIER, "ncf": "B0100000065", "itbis": "0.00",
    }
    _stub_receipts(rig, monkeypatch, [
        {"page": 1, "receipt": fields, "direction": "outflow", "kind_hint": "expense"}
        for _ in range(2)
    ])
    receipt = inbox._upload(rig, inbox.RECEIPT).json()["id"]
    parent = inbox._named_draft(rig, receipt)
    created = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert created.status_code == 200, created.text
    first, second = created.json()["draft_ids"]
    assert any(
        candidate["draft_id"] == second for candidate in _dossier(rig, first)["duplicate_candidates"]
    )
    assert any(
        candidate["draft_id"] == first for candidate in _dossier(rig, second)["duplicate_candidates"]
    )



@pytest.mark.usefixtures("feature")
def test_full_export_omits_the_converted_parent_and_keeps_one_shared_original(
    rig, monkeypatch, faker,
):
    import json

    from tests.business.receipt_stub import receipt_month
    from tests.test_business_export_postgres import unpack

    _, parent, _ = _source(rig, monkeypatch, faker)
    created = _create(rig, parent, _dossier(rig, parent)["version"], [1, 2])
    assert created.status_code == 200, created.text
    children = created.json()["draft_ids"]
    start, end = receipt_month()
    result = rig.client.get(
        f"{inbox.API}/business/exports",
        params={"start": start.isoformat(), "end": end.isoformat()},
        headers=rig.alice.headers,
    )
    assert result.status_code == 200, result.text[:200] if not result.is_success else ""
    manifest = json.loads(unpack(result.content)["manifest.json"])
    assert {entry["draft_id"] for entry in manifest["unresolved_drafts"]} == set(children)
    assert len(manifest["sources"]) == 1
    assert set(manifest["sources"][0]["draft_ids"]) == set(children)


@pytest.mark.usefixtures("feature")
def test_one_receipt_with_conflicting_lines_waits_for_review_with_its_old_list(
    rig, monkeypatch, faker,
):
    from argus.domain.ingestion.documents.config import DocumentExtractionSettings
    from argus.domain.ingestion.documents.extractor import DocumentExtractor

    from tests.ingestion.test_receipt_document_reader import _capture, _one

    reply, _ = _one(faker)
    first = reply["observations"][0]
    first["amount"] = "120.00"
    reply["observations"].append({**first, "row": 2, "amount": "70.00"})
    calls = _capture(monkeypatch, reply)
    monkeypatch.setattr(
        rig.documents, "extractor", DocumentExtractor(DocumentExtractionSettings(enabled=True)),
    )

    saved = inbox._upload(rig, inbox.RECEIPT)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()["id"]
    draft = inbox._named_draft(rig, receipt)
    detail = _dossier(rig, draft)
    assert inbox._group(rig, receipt) == ("attention", "check_details")
    assert detail["bandeja_group"]["reason"] == "check_details"
    assert [Decimal(item["amount"]) for item in detail["read_purchases"]] == [Decimal(120), Decimal(70)]
    assert detail["read_total"] == "210.51" and detail["unrecorded_purchases"] == 2
    assert detail.get("document_list") is None
    assert _create(rig, draft, detail["version"], [1]).status_code == 404
    assert len(calls) == 1


@pytest.mark.usefixtures("feature")
def test_bundle_creation_uses_the_existing_worker_and_its_actual_reader(
    rig, monkeypatch, faker,
):
    from argus.domain.ingestion.documents.config import DocumentExtractionSettings
    from argus.domain.ingestion.documents.extractor import DocumentExtractor

    from tests.ingestion.test_receipt_document_reader import _capture, _many
    from tests.tax_id_support import business_rnc

    own_rnc = business_rnc()
    profile = inbox._get(rig, "/business/fiscal-profile")
    saved = rig.client.patch(
        f"{inbox.API}/business/fiscal-profile",
        json={
            "name": profile["name"], "previous_name": profile["name"],
            "tax_id": {"type": "rnc", "value": own_rnc}, "previous_tax_id": None,
        },
        headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
    )
    assert saved.status_code == 200, saved.text
    reply, merchant = _many(faker)
    buyer = faker.company()
    reply["receipts"][0].update(rnc=own_rnc, buyer_rnc=inbox.SUPPLIER, buyer_name=buyer)
    calls = _capture(monkeypatch, reply)
    monkeypatch.setattr(
        rig.documents, "extractor", DocumentExtractor(DocumentExtractionSettings(enabled=True))
    )
    uploaded = inbox._upload(rig, inbox.RECEIPT)
    assert uploaded.status_code == 200, uploaded.text
    parent = inbox._named_draft(rig, uploaded.json()["id"])
    initial = _dossier(rig, parent)
    assert initial["document_list"]["documents"][0]["merchant"] == merchant
    made = _create(rig, parent, initial["version"], [1, 2])
    assert made.status_code == 200, made.text
    first, second = (_dossier(rig, child) for child in made.json()["draft_ids"])
    assert first["facts"]["amount"]["value"] == "210.51"
    assert first["due_on"] is None
    assert (first["document_type"], first["document_type_detected"]) == ("venta", True)
    assert first["facts"]["kind"]["value"] == "income"
    assert first["facts"]["counterparty"]["value"] == buyer
    assert second["facts"]["amount"]["value"] is None
    assert second["facts"]["kind"]["value"] is None
    assert second["due_on"] is None
    sold, _ = made.json()["draft_ids"]
    reviewed = inbox._review(rig, {"draft_id": sold, "version": first["version"]}, {
        "document_type": "recibo",
    })
    assert (reviewed["document_type"], reviewed["document_type_detected"]) == ("recibo", False)
    assert reviewed["facts"]["kind"]["value"] == "expense"
    assert reviewed["facts"]["kind"]["origin"] == "member_set"
    assert reviewed["facts"]["counterparty"]["value"] == merchant
    assert len(calls) == 1


@pytest.mark.usefixtures("feature")
def test_a_source_shared_with_an_unrelated_record_cannot_make_a_receipt_document_family(
    rig, monkeypatch, faker,
):
    _, parent, _ = _source(rig, monkeypatch, faker)
    other = inbox._named_draft(rig, inbox._read(rig))
    with Connection.connect(inbox.shared.DSN) as db:
        db.execute(
            "insert into public.business_draft_sources(space_id,draft_id,source_id)"
            " select space_id,%s,source_id from public.business_draft_sources where draft_id=%s",
            (other, parent),
        )
    dossier = _dossier(rig, parent)
    assert dossier["document_list"]["create_available"] is False
    answer = _create(rig, parent, dossier["version"], [1])
    assert answer.status_code == 422, answer.text
