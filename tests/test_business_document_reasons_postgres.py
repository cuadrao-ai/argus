"""Over HTTP, on the real app, Auth and Postgres: a document that is not this
Business's says so on every way in, a change of type settles it, a person may
accept over it alone, the export then decides as it does for any other record,
and none of it adds a statement to a list or a dossier."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import get_args
from uuid import uuid4

import pytest
from argus.api.documents import documents_service
from argus.domain.business.document_type import PRINTED_PARTIES, SideReason
from loguru import logger
from psycopg import Connection
from psycopg.types.json import Jsonb

from tests import test_business_document_type_postgres as documents
from tests import test_business_listos_postgres as inbox
from tests import test_business_receipt_documents_postgres as scans
from tests import test_business_receipt_parts_postgres as parts
from tests import test_business_receipt_uploader_routes_postgres as uploading
from tests import test_financial_accounts_postgres as shared
from tests.business.receipt_stub import receipt_date
from tests.business_accept_support import accepting
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_support as wa
from tests.tax_id_support import business_rnc
from tests.test_business_request_statements_postgres import send
from tests.test_business_scope_switch_routes_postgres import API, _as

pytestmark = inbox.pytestmark
people = inbox.people
rig = inbox.rig
typed = documents.web
web = uploading.web
phone = uploading.phone

CLIENT_RNC = business_rnc()
#: A receipt made out to somebody else, and what the dossier says of it.
MADE_OUT = {"buyer_name": "Cliente Ejemplo", "buyer_rnc": CLIENT_RNC}
SAID = {
    "made_out_to_other": (None, {"name": "Cliente Ejemplo", "tax_id": CLIENT_RNC})
}


def _said(world, draft_id: str) -> dict:  # noqa: ANN001
    """Each reason about whose document this is: its field and the party it names."""

    shown = parts._dossier(world, draft_id)
    return {
        code: (shown["reasons"][code]["field"], shown["reasons"][code].get("party"))
        for code in shown["listo_gaps"]
        if code in get_args(SideReason)
    }


def _uploaded(rig, monkeypatch) -> str:  # noqa: ANN001
    return inbox._named_draft(rig, inbox._read(rig, MADE_OUT))


def _read_again(rig, monkeypatch) -> str:  # noqa: ANN001
    rig.stub.failure = "extraction_provider_failed"
    receipt = inbox._upload(rig, inbox.RECEIPT + b"\xc1").json()["id"]
    inbox._set_read(rig, 61, MADE_OUT)
    again = parts._read_again(rig, receipt)
    assert again.status_code == 200, again.text
    return inbox._named_draft(rig, receipt)


def _emailed(rig, monkeypatch) -> str:  # noqa: ANN001
    set_read = inbox._set_read
    monkeypatch.setattr(
        inbox,
        "_set_read",
        lambda rig, index, read: set_read(rig, index, {**read, **MADE_OUT}),
    )
    _, receipt, _ = inbox._delivered(rig, monkeypatch, inbox.RECEIPT + b"\xc2")
    return inbox._named_draft(rig, receipt)


def _scanned(rig, monkeypatch) -> str:  # noqa: ANN001
    """One of the two documents a scan holds; the other names no buyer."""

    monkeypatch.setenv(scans.SWITCH, "true")
    scans._stub_receipts(
        rig,
        monkeypatch,
        [
            {
                "page": 1,
                "direction": "outflow",
                "kind_hint": "expense",
                "receipt": {
                    "merchant": f"Proveedor {number}",
                    "occurred_on": receipt_date(),
                    "total": f"{number}00.00",
                    "currency": "DOP",
                    "rnc": inbox.SUPPLIER,
                    "ncf": f"B010000006{number}",
                    "itbis": "9.00",
                    **buyer,
                },
            }
            for number, buyer in ((1, MADE_OUT), (2, {}))
        ],
    )
    inbox._set_read(rig, 47, {})
    uploaded = inbox._upload(rig, inbox.RECEIPT + b"\xc3")
    assert uploaded.status_code == 200, uploaded.text
    parent = inbox._named_draft(rig, uploaded.json()["id"])
    version = parts._dossier(rig, parent)["version"]
    made = scans._create(rig, parent, version, [1, 2])
    assert made.status_code == 200, made.text
    named, silent = made.json()["draft_ids"]
    assert _said(rig, silent) == {}
    return named


@pytest.mark.parametrize("way_in", [_uploaded, _read_again, _emailed, _scanned])
def test_every_way_in_says_who_the_document_names(rig, monkeypatch, way_in) -> None:  # noqa: ANN001
    uploading._set_whatsapp_tax_id(rig)

    assert _said(rig, way_in(rig, monkeypatch)) == SAID


def test_a_whatsapp_file_keeps_its_parties_for_a_later_type_change(web, phone) -> None:  # noqa: ANN001
    """It arrives made out to the Business that takes it, so it says nothing
    until a person calls it a sale."""

    source = phone(wa.ALICE_PHONE, wa.RECEIPT_PNG + b"\x21")
    read = asyncio.run(read_receipt(documents_service(), web.alice.id, source))
    assert read == "prepared"
    listed, _ = uploading._listed(web, web.alice, None)
    [capture] = [row for row in listed.values() if row["channel"] == "whatsapp"]
    draft = documents._receipt(web, capture["id"])["draft_id"]
    assert _said(web, draft) == {}

    for document_type, said in (
        ("venta", {"looks_like_purchase": ("document_type", None)}),
        ("recibo", {}),
    ):
        retyped = documents._review(web, draft, {"document_type": document_type})
        assert retyped.status_code == 200, retyped.text
        assert _said(web, draft) == said


@pytest.mark.usefixtures("receipt_parts_on")
@pytest.mark.parametrize("joined", [False, True], ids=["added", "joined"])
def test_the_reading_of_two_files_answers_until_they_are_separated(rig, joined) -> None:  # noqa: ANN001
    own = uploading._set_whatsapp_tax_id(rig)
    kept = inbox._named_draft(rig, inbox._read(rig, MADE_OUT))
    other = inbox._named_draft(rig, inbox._read(rig)) if joined else None
    assert _said(rig, kept) == SAID

    inbox._set_read(rig, 71, {"buyer_rnc": own})
    landed = (
        parts._join(rig, [kept, other])
        if joined
        else parts._add(rig, kept, inbox.RECEIPT + b"\xc4")
    )
    assert landed.status_code == 200, landed.text
    assert _said(rig, kept) == {}

    assert parts._separate(rig, kept).status_code == 200
    assert _said(rig, kept) == SAID


def _declared(web, account: str, draft: str, ncf: str, thousands: int) -> dict:  # noqa: ANN001
    """The dossier of a purchase with everything the 606 asks for."""

    fiscal = documents.PURCHASE_606
    saved = documents._review(
        web,
        draft,
        {
            "facts": documents._facts(
                "expense", f"{thousands * 1180}.00", "2026-09-16", account
            ),
            "dgii": {
                "fiscal": {
                    **fiscal["fiscal"],
                    "ncf": ncf,
                    "itbis": f"{thousands * 180}.00",
                },
                "declaration": {
                    **fiscal["declaration"],
                    "goods_amount": f"{thousands * 1000}.00",
                    "paid_on": "2026-09-16",
                },
            },
        },
    )
    assert saved.status_code == 200, saved.text
    return documents._dossier(web, draft)


def _post_accept(world, draft: str, body: dict):  # noqa: ANN001, ANN202
    return world.client.post(
        f"{API}/business/drafts/{draft}/approve",
        json=body,
        headers={**world.alice.headers, "Idempotency-Key": str(uuid4())},
    )


def test_an_accept_that_names_the_reason_records_it_and_the_export_treats_it_alike(
    typed,  # noqa: ANN001
) -> None:
    documents._own_rnc(typed, documents.OWN_RNC)
    account = documents._account(typed)
    flagged, plain = (
        documents._upload(
            typed,
            documents.SUPPLIER_RNC,
            ncf=ncf,
            total=total,
            buyer_rnc=buyer,
            occurred_on="2026-09-16",
        )["draft_id"]
        for ncf, total, buyer in (
            ("B0100000031", "1180.00", CLIENT_RNC),
            ("B0100000032", "2360.00", None),
        )
    )
    shown = _declared(typed, account, flagged, "B0100000031", 1)
    ready = _declared(typed, account, plain, "B0100000032", 2)
    gaps = ["made_out_to_other"]
    assert (shown["listo_gaps"], shown["confirmable"]) == (gaps, gaps)
    assert ready["listo_gaps"] == []

    named = accepting(shown, "record_expense")
    unnamed = {key: value for key, value in named.items() if key != "accept_gaps"}
    refused = _post_accept(typed, flagged, unnamed)
    assert (refused.status_code, refused.json()["code"]) == (422, "not_listo")
    assert refused.json()["context"] == {"gaps": gaps, "confirmable": gaps}
    assert documents._report(typed) == []

    for draft, body in ((flagged, named), (plain, accepting(ready, "record_expense"))):
        accepted = _post_accept(typed, draft, body)
        assert accepted.status_code == 200, accepted.text
        assert documents._family(typed, draft) == ("purchase", ("purchase",))
        assert _said(typed, draft) == {}
    rows = {row["draft_id"]: row for row in documents._report(typed)}
    assert rows[flagged]["missing"] == rows[plain]["missing"]
    line = ("expense", "606")
    assert documents._dgii(typed) == ({flagged: line, plain: line}, 2, 0)


@pytest.mark.parametrize("first", ["retype", "accept", "at_once"])
def test_a_type_change_and_an_accept_of_one_version_leave_one_whole_answer(
    rig,  # noqa: ANN001
    first: str,
) -> None:
    """Bob changes the type while Alice accepts what she still has open."""

    uploading._set_whatsapp_tax_id(rig)
    draft = _uploaded(rig, None)
    shown = parts._dossier(rig, draft)
    together = Barrier(2 if first == "at_once" else 1, timeout=8)

    def retype():  # noqa: ANN202
        together.wait()
        return rig.client.patch(
            f"{API}/business/drafts/{draft}/review",
            json={"version": shown["version"], "document_type": "venta"},
            headers={**_as(rig.bob, rig.grant_a), "Idempotency-Key": str(uuid4())},
        )

    def accept():  # noqa: ANN202
        together.wait()
        return _post_accept(rig, draft, accepting(shown, "record_expense"))

    if first == "at_once":
        with ThreadPoolExecutor(max_workers=2) as pool:
            sent = [pool.submit(change) for change in (retype, accept)]
            retyped, accepted = [answer.result(timeout=30) for answer in sent]
    elif first == "retype":
        retyped, accepted = retype(), accept()
    else:
        accepted, retyped = accept(), retype()

    won = {"retype": (200, 409), "accept": (409, 200)}
    answers = (retyped.status_code, accepted.status_code)
    assert answers in ([won[first]] if first in won else won.values()), (
        retyped.text,
        accepted.text,
    )
    recorded = accepted.status_code == 200
    after = parts._dossier(rig, draft)
    assert (inbox._state({"draft_id": draft})[0], after["document_type"]) == (
        ("accepted", "recibo") if recorded else ("open", "venta")
    )
    assert inbox._money(rig) == int(recorded)


def test_a_key_older_code_does_not_know_stays_beside_the_business(rig) -> None:  # noqa: ANN001
    """A deploy and a rollback run two versions at once: a record that holds a
    key only the newer one writes still opens, lists, edits and accepts."""

    receipt = inbox._read(rig)
    draft = inbox._named_draft(rig, receipt)
    newer = {"kept_by_newer_code": {"value": 1}}
    with Connection.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_import_events set resolution=resolution||%s"
            " where id=%s",
            (Jsonb(newer), draft),
        )
    assert inbox._group(rig, receipt) == ("listo", None)
    inbox._review(
        rig,
        inbox._named(rig, receipt),
        {"facts": {"counterparty": {"state": "known", "value": "Proveedor Ejemplo"}}},
    )
    accepted = inbox._approve_alone(rig, inbox._named(rig, receipt))
    assert accepted.status_code == 200, accepted.text
    with Connection.connect(shared.DSN) as db:
        [resolution] = db.execute(
            "select resolution from public.financial_import_events where id=%s", (draft,)
        ).fetchone()
    assert resolution["kept_by_newer_code"] == newer["kept_by_newer_code"]


def test_the_reasons_add_no_statement_to_a_list_of_fifty_or_a_dossier(rig) -> None:  # noqa: ANN001
    """The same fifty drafts, all naming somebody else, and then as code from
    before the parties were kept left them, where no side is judged."""

    uploading._set_whatsapp_tax_id(rig)
    receipts = [inbox._read(rig, MADE_OUT) for _ in range(50)]
    draft = inbox._named_draft(rig, receipts[0])

    def measured() -> tuple[dict, dict, set]:
        owner = rig.alice.headers
        reads = {
            "Bandeja": ("/business/receipts", {"view": "inbox"}),
            "dossier": (f"/business/drafts/{draft}/dossier", {}),
        }
        sent = {
            name: send(rig, "GET", path, params=params, headers=owner)
            for name, (path, params) in reads.items()
        }
        assert {answer.status for answer in sent.values()} == {200}
        items = sent["Bandeja"].body["items"]
        assert {row["id"] for row in items} == set(receipts)
        return (
            {name: answer.statements for name, answer in sent.items()},
            {name: answer.duration_ms for name, answer in sent.items()},
            {row["bandeja_group"]["reason"] for row in items},
        )

    judged, judged_ms, reasons = measured()
    with Connection.connect(shared.DSN) as db:
        db.execute(
            "update public.financial_import_events set resolution=resolution-%s"
            " where owner_space_id=%s",
            (PRINTED_PARTIES, rig.alice.space_id),
        )
    silent, silent_ms, none = measured()

    logger.info(
        "document reasons on 50 drafts: statements {} without, {} with; ms {}, {}",
        silent, judged, silent_ms, judged_ms,
    )
    assert (reasons, none) == ({"made_out_to_other"}, {None})
    assert judged == silent
