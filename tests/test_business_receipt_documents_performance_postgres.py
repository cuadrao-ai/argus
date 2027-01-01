"""Statement counts for receipt document families on the real Business routes."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest
from loguru import logger
from psycopg import Connection

from tests import test_business_dossier_standing_postgres as standings
from tests import test_business_listos_postgres as inbox
from tests.business.receipt_stub import receipt_date, receipt_day
from tests.test_business_one_read_postgres import watched
from tests.test_business_receipt_documents_postgres import (
    SWITCH,
    _create,
    _dossier,
    _stub_receipts,
)
from tests.test_business_receipt_parts_postgres import _join, _pair
from tests.test_business_request_statements_postgres import send, written

pytestmark = inbox.pytestmark
people = inbox.people
rig = inbox.rig
register = standings.register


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


_FIXTURE_VALUES = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    r"|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
    r"|(?<=scope-alice-)[0-9a-f]{8}(?=@example\.test)"
    r'|(?<="completion_cursor":")[0-9a-f]{64}'
)


def _masked_payload(body: dict) -> dict:
    """Mask fixture IDs, times and cursors; keep all wire values and reference links."""
    if "capabilities" in body:
        body = {**body, "capabilities": sorted(body["capabilities"])}
    if body.get("upload_year") == receipt_day().year:
        body = {**body, "upload_year": "<upload-year>"}
    aliases = {}
    wire = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    wire = _FIXTURE_VALUES.sub(
        lambda match: aliases.setdefault(match[0], f"<fixture{len(aliases)}>"), wire
    )
    return json.loads(wire.replace(receipt_date(), "<receipt-date>"))


@pytest.mark.usefixtures("receipt_parts_on")
def test_switch_off_matches_the_base_for_duplicates_registry_and_joined_drafts(rig, monkeypatch, register):
    monkeypatch.delenv(SWITCH, raising=False)
    register(inbox.SUPPLIER, "ACTIVO")
    receipts, drafts = _pair(rig)
    kept = drafts[0]
    inbox._set_read(rig, 77, {})
    joined = _join(rig, list(reversed(drafts)))
    assert joined.status_code == 200, joined.text
    assert joined.json()["draft_id"] == kept
    recorded = inbox._approve_alone(
        rig, {"draft_id": kept, "version": _dossier(rig, kept)["version"]},
    )
    assert recorded.status_code == 200, recorded.text
    inbox._set_read(rig, 77, {"ncf": "B0100000079"})
    repeated = inbox._upload(rig, inbox.RECEIPT + b"same facts as the joined purchase")
    assert repeated.status_code == 200, repeated.text
    repeat = repeated.json()["id"]
    invalid = inbox._read(rig, {"rnc": inbox.BAD_CHECK_DIGIT})
    listing, _ = _count(rig, "/business/receipts", params={"view": "all"})
    rows = {row["id"]: row for row in listing.body["items"]}
    assert set(rows) == {receipts[0], repeat, invalid}
    assert rows[receipts[0]]["part_count"] == 2
    assert rows[repeat]["bandeja_group"]["reason"] == "duplicate"
    assert rows[invalid]["bandeja_group"]["reason"] == "invalid_rnc"

    dossier = {key: _dossier(rig, draft) for key, draft in (
        ("joined", kept),
        ("repeat", inbox._named_draft(rig, repeat)),
        ("invalid", inbox._named_draft(rig, invalid)),
    )}
    assert [part["receipt_id"] for part in dossier["joined"]["parts"]] == list(receipts)
    assert dossier["joined"]["rnc_registry_status"] == "verificado"
    assert any(flag["code"] == "rnc_check_digit" for flag in dossier["invalid"]["review_flags"])
    [candidate] = dossier["repeat"]["duplicate_candidates"]
    assert candidate["draft_id"] == kept and candidate["basis"] == "read_facts"
    other = candidate["comparison"]["other"]
    assert other["file"]["connection_id"] == receipts[0]
    assert other["approved_at"] == dossier["joined"]["approval_result"]["approved_at"]

    # Full payloads captured at ad201082c6d2a2aa14d3dd98f15be8e3c4507ca8,
    # with additive title provenance (#2941) and inherited history fields (#2959),
    # and a possible repeat no person settled never confirmable (#2997).
    fixture = Path(__file__).parent / "business/fixtures/receipt_documents_off.json"
    expected = json.loads(fixture.read_text(encoding="utf-8"))
    actual = {"bandeja": listing.body, **dossier}
    assert actual.keys() == expected.keys()
    for name, payload in actual.items():
        assert _masked_payload(payload) == expected[name], name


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
