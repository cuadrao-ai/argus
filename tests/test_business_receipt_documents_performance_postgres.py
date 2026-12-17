"""Statement counts for receipt document families on the real Business routes."""

from collections import Counter

import pytest
from loguru import logger
from psycopg import Connection

from tests import test_business_listos_postgres as inbox
from tests.business.receipt_stub import receipt_date
from tests.test_business_one_read_postgres import watched
from tests.test_business_receipt_documents_postgres import (
    SWITCH,
    _create,
    _dossier,
    _stub_receipts,
)
from tests.test_business_request_statements_postgres import send, written

pytestmark = inbox.pytestmark
people = inbox.people
rig = inbox.rig


def bundle(rig, count, *, index=50, repeats=False):
    """One file with `count` receipts, still unconverted."""

    inbox._set_read(rig, index, {})
    with pytest.MonkeyPatch.context() as patch:
        _stub_receipts(rig, patch, [
            {
                "page": 1, "direction": "outflow", "kind_hint": "expense",
                "receipt": {
                    "merchant": f"Supplier {index}/{0 if repeats else row}",
                    "occurred_on": receipt_date(),
                    "total": f"{200 + (0 if repeats else row)}.00",
                    "currency": "DOP",
                    "rnc": inbox.BAD_CHECK_DIGIT if repeats else inbox.SUPPLIER,
                    "ncf": f"B01{index * 500 + (0 if repeats else row):08d}",
                    "itbis": "9.00",
                },
            }
            for row in range(count)
        ])
        uploaded = inbox._upload(rig, inbox.RECEIPT + index.to_bytes(4, "big"))
    assert uploaded.status_code == 200, uploaded.text
    receipt = uploaded.json()["id"]
    return receipt, inbox._named_draft(rig, receipt)


def _count(rig, path, **kwargs):
    with watched() as (queries, _):
        answer = send(rig, "GET", path, headers=rig.alice.headers, **kwargs)
    assert answer.status == 200, answer.body
    return answer, Counter(queries)


def test_receipt_document_reads_stay_flat_with_more_children(rig, monkeypatch):
    monkeypatch.setenv(SWITCH, "true")
    _, parent = bundle(rig, 21, repeats=True)
    # One warning before the first measurement, the same kind as at 20:
    # keep one receipt uncreated independently of how many copies were made.
    inbox._set_read(rig, 100, {
        "merchant": "Supplier 50/0", "total": "200.00", "occurred_on": receipt_date(),
        "rnc": inbox.BAD_CHECK_DIGIT, "ncf": "B0100025000", "itbis": "9.00",
    })
    rig.stub.rows[0]["amount"] = "200.00"
    repeated = inbox._upload(rig, inbox.RECEIPT + b"same purchase uploaded alone")
    assert repeated.status_code == 200, repeated.text
    measured = []
    child = None
    for size, indexes in ((1, [1]), (20, list(range(2, 21)))):
        created = _create(rig, parent, _dossier(rig, parent)["version"], indexes)
        assert created.status_code == 200, created.text
        listed, list_queries = _count(rig, "/business/receipts", params={"view": "all"})
        shown, parent_queries = _count(rig, f"/business/drafts/{parent}/dossier")
        child = child or created.json()["draft_ids"][0]
        child_dossier, child_queries = _count(rig, f"/business/drafts/{child}/dossier")
        assert len(listed.body["items"]) == size + 1
        row = next(row for row in listed.body["items"] if row["id"] == child)
        assert row["error_code"] == "possible_duplicate"
        assert sum(row["draft_id"] is not None for row in shown.body["document_list"]["documents"]) == size
        assert child_dossier.body["document_origin"]["count"] == 21
        measured.append([(found.statements, trace) for found, trace in (
            (listed, list_queries), (shown, parent_queries), (child_dossier, child_queries),
        )])
    counts = {name: (before, after) for name, (before, _), (after, _) in zip(
        ("Bandeja", "parent dossier", "child dossier"), *measured, strict=True,
    )}
    logger.info("receipt document counts at 1 and 20: {}", counts)
    assert all(one == twenty for one, twenty in counts.values()), counts


def test_receipt_documents_off_does_not_read_or_send_family_data(rig, monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    receipt, parent = bundle(rig, 2)
    ordinary = inbox._read(rig)
    draft = inbox._named_draft(rig, ordinary)
    listing, list_sql = _count(rig, "/business/receipts", params={"view": "all"})
    dossier, dossier_sql = _count(rig, f"/business/drafts/{parent}/dossier")
    normal, normal_sql = _count(rig, f"/business/drafts/{draft}/dossier")
    assert {row["id"] for row in listing.body["items"]} == {receipt, ordinary}
    assert "document_list" not in dossier.body
    assert "document_origin" not in dossier.body
    assert "document_list" not in normal.body
    assert "document_origin" not in normal.body
    assert all("source_receipt_id" not in row for row in listing.body["items"])
    assert dossier.statements == normal.statements
    assert dossier_sql == normal_sql
    assert not any(
        token in statement
        for statement in list_sql.keys() | dossier_sql.keys()
        for token in ("business_receipt_documents", "business_receipt_document_read_states",
                      "receipt_count", "receipt_documents")
    )


def test_create_documents_batches_every_lookup_and_writes_one_revision_per_child(rig, monkeypatch):
    monkeypatch.setenv(SWITCH, "true")
    counts = {}
    for size in (1, 20):
        _, parent = bundle(rig, 21, index=50 + size, repeats=True)
        version = _dossier(rig, parent)["version"]
        with watched() as (queries, _):
            created = send(
                rig, "POST", f"/business/drafts/{parent}/create-documents",
                headers=written(rig), json={"version": version, "document_indexes": list(range(1, size + 1))},
            )
        assert created.status == 200, created.body
        ids = created.body["draft_ids"]
        assert len(set(ids)) == size
        counts[size] = sum(sql.lower().startswith(("select", "with")) for sql in queries)
        if size == 20:
            large = queries
        with Connection.connect(inbox.shared.DSN) as db:
            [saved] = db.execute(
                "select count(*) from public.business_draft_revisions"
                " where draft_id=any(%s::uuid[]) and part_change->>'action'='document_created'",
                (ids,),
            ).fetchone()
            assert saved == size
    logger.info("create lookup counts for 1 and 20 children: {}", counts)
    assert counts[1] == counts[20], counts
    assert sum("select business_rnc from public.spaces" in sql for sql in large) == 1
    assert sum("state = any" in sql and "resolution" in sql for sql in large) == 1
