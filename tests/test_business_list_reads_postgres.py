"""Over HTTP, on the real app, Auth and Postgres: the receipt list, its counts,
a receipt, Inicio, the month close and the export preview take the same number
of statements however many receipts the Business holds, and answer exactly as
the reads they replaced: every field, the money to the cent, the same order
and the same list version."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone

import psycopg
import pytest
from argus.domain.business import reporting_file
from argus.domain.ingestion.email_intake.store import email_connection_standing

from tests import test_business_listos_postgres as listos
from tests import test_financial_accounts_postgres as shared
from tests.business.test_business_api import RECEIPT
from tests.business_list_mix import KINDS, MONTH, MixStub, seed
from tests.business_list_old_path import old_path
from tests.test_business_scope_switch_routes_postgres import API, _as

pytestmark = listos.pytestmark
people = listos.people
listos_rig = listos.rig
#: The one instant both paths export at: the preview names its files to the
#: minute of the transaction it reads in, and each path reads in its own.
EXPORTED_AT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
PREVIEW = {"schema_version": 2, "filters": {"record_families": ["purchase"]}}
READS = (
    ("GET", "/business/receipts", {"view": "all"}),
    ("GET", "/business/receipts", {"view": "inbox"}),
    ("GET", "/business/receipt-activity", {}),
    ("GET", "/business/overview", MONTH),
    ("GET", "/business/overview", {"from": "2026-10-01", "to": "2026-11-30"}),
    ("GET", "/business/month-close", {"month": "2026-11"}),
    ("GET", "/business/month-close", {"month": "2026-10"}),
    ("POST", "/business/reports/export/preview", {"report": PREVIEW}),
    (
        "POST",
        "/business/reports/export/preview",
        {"report": {**PREVIEW, "filters": {"record_families": ["sale"]}}},
    ),
)


@pytest.fixture
def rig(listos_rig, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN001, ANN201
    """The listos rig, its stub reading each upload by its bytes."""

    stub = MixStub()
    monkeypatch.setattr(listos_rig.documents, "extractor", stub)
    listos_rig.stub = stub
    return listos_rig


def _answer(rig, method: str, path: str, params: dict, headers: dict):  # noqa: ANN001, ANN202
    if method == "POST":
        answer = rig.client.post(f"{API}{path}", json=params, headers=headers)
    else:
        answer = rig.client.get(f"{API}{path}", params=params, headers=headers)
    assert answer.status_code == 200, (path, answer.text)
    return answer.headers.get("etag"), answer.json()


def _answers(rig, receipts: list[str], headers: dict) -> list:  # noqa: ANN001
    return [_answer(rig, *read, headers) for read in READS] + [
        _answer(rig, "GET", f"/business/receipts/{receipt}", {}, headers)
        for receipt in receipts
    ]


def _statements(rig, monkeypatch: pytest.MonkeyPatch) -> Counter:  # noqa: ANN001
    """Statements each read sends, by read."""

    sent: Counter = Counter()
    current = [""]
    execute = psycopg.Cursor.execute

    def counted(cursor, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        sent[current[0]] += 1
        return execute(cursor, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Cursor, "execute", counted)
        for method, path, params in READS:
            current[0] = f"{method} {path} {sorted(params)}"
            _answer(rig, method, path, params, rig.alice.headers)
    return sent


def test_the_reads_answer_as_the_reads_they_replaced(
    rig,
    monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
) -> None:
    # An emailed receipt whose sender is no longer authorized: the list reads
    # its delivery and the sender's rule. Its comprobante repeats no seeded one.
    rig.reads = iter(range(9_001, 10_000))
    runtime, emailed, original = listos._delivered(rig, monkeypatch, RECEIPT + b"\xa7")
    [rule] = runtime.store.list_senders(rig.alice.space_id)
    runtime.store.remove_sender(rig.alice.space_id, rule.id)
    kinds = seed(rig, rig.alice, 2 * len(KINDS), workers=3)
    seed(rig, rig.bob, len(KINDS), first=10_001, workers=3)
    receipts = [*kinds, emailed, original]
    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file,
        "read_export_source",
        lambda *args, **kwargs: replace(
            read_export_source(*args, **kwargs), observed_at=EXPORTED_AT
        ),
    )
    for headers in (rig.alice.headers, _as(rig.bob, rig.grant_a)):
        batched = _answers(rig, receipts, headers)
        with old_path():
            before = _answers(rig, receipts, headers)
        assert batched == before

    _, listed = _answer(
        rig, "GET", "/business/receipts", {"view": "all"}, rig.alice.headers
    )
    assert Counter(
        kinds.get(row["id"], row["channel"]) for row in listed["items"]
    ) == Counter([*kinds.values(), "email", "email"])
    assert {
        row["bandeja_group"]["reason"] for row in listed["items"] if row["id"] == emailed
    } == {"unverified_sender"}
    with psycopg.connect(shared.DSN) as db:
        # However the id is spelled, the sender check finds the email.
        assert [
            email_connection_standing(db, rig.alice.space_id, spelled, hold=False)
            for spelled in (emailed, emailed.upper())
        ] == ["new", "new"]
    _, overview = _answer(rig, "GET", "/business/overview", MONTH, rig.alice.headers)
    # Accepted and restored purchases count; pending, deleted, Personal, sales
    # and October ones do not. Each currency on its own.
    assert overview["totals"] == [
        {"currency": "DOP", "amount": "4062.62", "count": 4},
        {"currency": "USD", "amount": "2027.27", "count": 2},
    ]
    assert overview["fiscal_totals"] == overview["totals"]
    assert overview["without_fiscal_totals"] == []
    assert overview["outside_period_count"] == 2


def test_each_read_sends_the_same_statements_for_more_receipts(
    rig,
    monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
) -> None:
    seed(rig, rig.alice, len(KINDS), workers=3)
    fewer = _statements(rig, monkeypatch)
    with old_path():
        fewer_before = _statements(rig, monkeypatch)
    seed(rig, rig.alice, len(KINDS), first=len(KINDS) + 1, workers=3)
    assert _statements(rig, monkeypatch) == fewer
    with old_path():
        more_before = _statements(rig, monkeypatch)
    assert all(more_before[read] > fewer_before[read] for read in fewer_before)
