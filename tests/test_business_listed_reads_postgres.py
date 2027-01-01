"""Over HTTP, on the real app, Auth and Postgres: a read of the whole Business
takes of each stored reading what a listed row uses, and every answer is the
one the whole reading gave: the list, its counts, Inicio, the month close, the
export preview, the updates, search, and what accept, delete and restore
answer. A reading that may still wait for its hand-off is listed whole, and a
read of one receipt takes all of it."""

from __future__ import annotations

from dataclasses import replace
from typing import NamedTuple
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import reporting_file
from argus.domain.business.actions import mutations
from argus.domain.ingestion.documents.models import (
    RECEIPT_PURCHASE_AMBIGUOUS,
    ExtractionBatch,
    ListedRead,
)
from psycopg.types.json import Jsonb

from tests import business_list_mix as mix
from tests import test_business_list_reads_postgres as list_reads
from tests import test_business_listos_postgres as listos
from tests import test_business_receipt_parts_postgres as parts
from tests import test_financial_accounts_postgres as shared
from tests.business.test_business_api import RECEIPT
from tests.business_accept_support import accepting
from tests.business_list_old_path import whole_reads
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = parts.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig
READS = (
    *list_reads.READS,
    ("GET", "/business/updates", {}),
    ("GET", "/business/search", {"q": "FERRETERIA"}),
    ("GET", "/business/search/matches", {"q": "FERRETERIA", "list": "bandeja"}),
)


class Others(NamedTuple):
    """One receipt of each kind the mixed seed has none of."""

    #: Its saved read is refused as a draft.
    refused: str
    unreadable: str
    #: Its saved read is not a draft yet and may still become one.
    waiting: str
    #: Its batch is an entry by hand that stopped before it reached review.
    by_hand: str
    #: Its reading holds an issue that its draft no longer records.
    ambiguous: str
    #: The first of two files read together as one receipt.
    joined: str
    #: The second, whose row holds the reading of both.
    part: str


def _upload(rig, content: bytes) -> str:  # noqa: ANN001
    uploaded = listos._upload(rig, content)
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


def _cut_off(rig, index: int) -> None:  # noqa: ANN001
    """What the stub reads next: a receipt cut off before its total, which
    names no supplier."""

    merchant = f"COLMADO {index}"
    rig.stub.complete = False
    rig.stub.rows = [dict(page=1, row=1, evidence="unclassified", merchant=merchant)]
    rig.stub.details = dict(merchant=merchant, occurred_on=f"{mix.MONTH_KEY}-10")


def _others(rig, monkeypatch: pytest.MonkeyPatch) -> Others:  # noqa: ANN001
    stub = rig.stub
    _cut_off(rig, 41)
    refused = _upload(rig, RECEIPT + b"refused")
    _cut_off(rig, 42)
    by_hand = _upload(rig, RECEIPT + b"by hand")
    _cut_off(rig, 45)
    ambiguous = _upload(rig, RECEIPT + b"ambiguous")
    stub.complete = True
    listos._set_read(rig, 43, {})
    stub.readable = False
    unreadable = _upload(rig, RECEIPT + b"unreadable")
    stub.readable = True
    listos._set_read(rig, 44, {})
    with monkeypatch.context() as refusing:
        refusing.setattr(mutations, "read_refusal", lambda _: "not_a_receipt")
        waiting = _upload(rig, RECEIPT + b"waiting")
    (joined, part), drafts = parts._pair(rig)
    listos._set_read(rig, 77, {})
    assert parts._join(rig, [drafts[1], drafts[0]]).status_code == 200
    with psycopg.connect(shared.DSN) as db:
        # A reading bound to its Business takes no change from a session that
        # runs its triggers.
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.financial_document_extractions set draft=draft-'error_code',"
            " batch=jsonb_set(batch,'{metadata,entered_by}','\"owner\"')"
            " where connection_id=%s",
            (by_hand,),
        )
        db.execute(
            "update public.financial_document_extractions set draft=draft-'error_code',"
            " batch=jsonb_set(batch,'{issues}',%s) where connection_id=%s",
            (Jsonb([{"code": RECEIPT_PURCHASE_AMBIGUOUS}]), ambiguous),
        )
    return Others(refused, unreadable, waiting, by_hand, ambiguous, joined, part)


def _answers(rig) -> list:  # noqa: ANN001
    return [list_reads._answer(rig, *read, rig.alice.headers) for read in READS]


def _same_from_whole_readings(rig) -> list:  # noqa: ANN001
    listed = _answers(rig)
    with whole_reads():
        assert _answers(rig) == listed
    return listed


def _acted(rig, path: str, body: dict | None = None) -> None:  # noqa: ANN001
    """One action. Its key sent again answers for the same action, from the
    whole readings, and every read after it answers the same from both."""

    headers = {**rig.alice.headers, "Idempotency-Key": str(uuid4())}

    def sent() -> dict:
        answer = rig.client.post(f"{API}{path}", json=body, headers=headers)
        assert answer.status_code == 200, (path, answer.text)
        return answer.json()

    answered = sent()
    with whole_reads():
        assert sent() == answered
    _same_from_whole_readings(rig)


def test_every_answer_is_the_one_the_whole_readings_gave(
    rig,
    monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
) -> None:
    kinds = mix.seed(rig, rig.alice, len(mix.KINDS), workers=3)
    others = _others(rig, monkeypatch)
    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file,
        "read_export_source",
        lambda *args, **kwargs: replace(
            read_export_source(*args, **kwargs), observed_at=list_reads.EXPORTED_AT
        ),
    )

    (_, listed), *_ = _same_from_whole_readings(rig)

    rows = {row["id"]: row for row in listed["items"]}
    assert set(kinds) < set(rows)
    assert [
        rows[receipt]["attention"]
        for receipt in (others.refused, others.unreadable, others.waiting, others.by_hand)
    ] == ["check_details", "unreadable", "interrupted", "other"]
    assert rows[others.ambiguous]["error_code"] == RECEIPT_PURCHASE_AMBIGUOUS
    assert rows[others.joined]["part_count"] == 2 and others.part not in rows

    accepted = mix._dossier(rig, rig.alice, mix._read(rig, rig.alice, 101, lambda i, d: {}))
    _acted(
        rig,
        f"/business/drafts/{accepted['draft_id']}/approve",
        accepting(accepted, accepted["approval_action"]),
    )
    removed = mix._dossier(rig, rig.alice, mix._read(rig, rig.alice, 102, lambda i, d: {}))
    for action in ("delete", "restore"):
        _acted(rig, f"/business/drafts/{removed['draft_id']}/{action}")

    purchase = next(receipt for receipt, kind in kinds.items() if kind == "purchase")
    whole = rig.documents.store.get(user_id=rig.alice.id, connection_id=purchase)
    shown = listos._get(rig, f"/business/receipts/{purchase}")["evidence"]
    assert shown["total"] == whole.receipt.total
    assert [line["amount"] for line in shown["lines"]] == [
        item.total for item in whole.receipt.items
    ]
    assert whole.receipt.total and whole.receipt.items


def test_a_listed_read_is_what_a_row_uses_of_its_stored_reading(
    rig,
    monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
) -> None:
    store, person = rig.documents.store, rig.alice.id
    clean = mix._read(rig, rig.alice, 1, lambda i, d: {})
    others = _others(rig, monkeypatch)
    with psycopg.connect(shared.DSN) as db:
        # A reading saved before its draft was: the row holds no draft and no file.
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.financial_document_extractions set draft=null,"
            "preparation_job=null,source_bytes=null,source_bucket=null,source_path=null,"
            "source_media_type=null,source_size_bytes=null,source_sha256=null,"
            "rebuilt_bucket=null,rebuilt_path=null,rebuilt_media_type=null,"
            "rebuilt_size_bytes=null,rebuilt_sha256=null where connection_id=%s",
            (clean,),
        )
        held = [
            row[0]
            for row in db.execute(
                "select connection_id::text from public.financial_document_extractions"
                " where user_id=%s",
                (person,),
            )
        ]

    listed = store.listed_reads(user_id=person, connection_ids=held)

    expected = {}
    for connection_id in held:
        draft = store.draft(user_id=person, connection_id=connection_id)
        reading = store.get(user_id=person, connection_id=connection_id)
        if reading is not None and (draft is None or draft.error_code is None):
            reading = ListedRead.model_validate(reading, from_attributes=True)
        expected[connection_id] = (draft, reading)
    assert listed == expected
    assert Others(*(type(listed[receipt][1]) for receipt in others)) == Others(
        refused=ExtractionBatch,
        unreadable=ExtractionBatch,
        waiting=ExtractionBatch,
        by_hand=ListedRead,
        ambiguous=ListedRead,
        joined=ListedRead,
        part=ListedRead,
    )
    assert listed[clean][0] is None and listed[clean][1].receipt.merchant == "FERRETERIA 1"
    assert listed[others.by_hand][1].entered_by == "owner"
    assert [issue.code for issue in listed[others.ambiguous][1].issues] == [
        RECEIPT_PURCHASE_AMBIGUOUS
    ]
    assert listed[others.part][1].receipt.merchant == "FERRETERIA 77"
