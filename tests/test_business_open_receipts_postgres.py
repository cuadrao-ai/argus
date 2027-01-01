"""Over HTTP, on the real app, Auth and Postgres: the reads that take a closed
receipt by its head alone answer exactly as when every receipt is read whole,
for each kind of receipt and for each person who reads."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import NamedTuple
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import reporting_file
from argus.domain.business.receipts import ReceiptHeads
from argus.domain.business.service import BusinessService

from tests import test_business_list_reads_postgres as reads
from tests import test_business_listos_postgres as listos
from tests import test_financial_accounts_postgres as shared
from tests.business_list_mix import KINDS, MONTH_KEY, _dossier, seed
from tests.business_list_old_path import whole_receipts
from tests.test_business_scope_switch_routes_postgres import API, _as

pytestmark = listos.pytestmark
people = listos.people
listos_rig = listos.rig
rig = reads.rig

#: The reads that take a closed receipt by its head, and the whole list.
READS = (
    ("GET", "/business/receipts", {"view": "inbox"}),
    ("GET", "/business/receipt-activity", {}),
    ("GET", "/business/month-close", {"month": MONTH_KEY}),
    ("POST", "/business/reports/export/preview", {"report": reads.PREVIEW}),
    ("GET", "/business/receipts", {"view": "all"}),
)
#: Where the accepted purchases and the open twins of the first two are seeded.
ACCEPTED_AT, TWINS_AT = 101, 111
#: Where the receipts of another person's own Business are seeded.
ELSEWHERE_AT = 10_001
ACCEPTED = next(kind for kind in KINDS if kind[0] == "accepted")
TWIN = ("twin", lambda i, d: {"ncf": f"B01{i - (TWINS_AT - ACCEPTED_AT):08d}"}, ())


def _answers(rig, headers: dict) -> list:  # noqa: ANN001
    found = []
    for method, path, params in READS:
        sent = {"json": params} if method == "POST" else {"params": params}
        answer = rig.client.request(method, f"{API}{path}", headers=headers, **sent)
        found.append((answer.status_code, answer.json()))
    return found


@contextmanager
def _heads_read() -> Iterator[list[ReceiptHeads]]:
    """The heads each read of the open receipts took."""

    taken: list[ReceiptHeads] = []
    loaded = BusinessService.open_receipts

    def recorded(self, scope, **kwargs):  # noqa: ANN001, ANN202
        receipts, rows = loaded(self, scope, **kwargs)
        taken.append(rows.heads)
        return receipts, rows

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BusinessService, "open_receipts", recorded)
        yield taken


def _crafted(rig, accepted: list[str]) -> tuple[set[str], set[str]]:  # noqa: ANN001
    """The stored states no seed reaches, each made of an accepted purchase:
    the uploads still read by their head, and those a rule reads whole."""

    plain, joined, several, other, unread, disconnected, leased, part, joined_to, asking = (
        accepted
    )
    draft = {
        receipt: _dossier(rig, rig.alice, receipt)["draft_id"]
        for receipt in (joined, other, part, joined_to, asking)
    }
    with psycopg.connect(shared.DSN, autocommit=True) as db:
        # Its upload links another purchase's draft too.
        db.execute(
            "insert into public.business_draft_sources (space_id,draft_id,source_id)"
            " select s.space_id,%s::uuid,s.id from public.business_sources s"
            " where s.connection_id=%s",
            (draft[other], several),
        )
        # Its read is gone, and so is the receipt.
        db.execute(
            "delete from public.financial_document_extractions where connection_id=%s",
            (unread,),
        )
        db.execute(
            "update public.financial_source_connections set status='disconnected',"
            "secret_ciphertext=null,secret_key_fingerprint=null,sync_cursor=null,"
            "attention_code=null,lease_holder=null,lease_until=null,disconnected_at=now()"
            " where id=%s",
            (disconnected,),
        )
        # Joined into another record, it is no document of the Business.
        db.execute(
            "update public.financial_import_events"
            " set resolution=resolution||jsonb_build_object('joined_into',%s::text) where id=%s",
            (str(uuid4()), draft[joined]),
        )
        # A read holds its upload now.
        db.execute(
            "update public.financial_source_connections"
            " set lease_holder='a read',lease_until=now()+interval '10 minutes' where id=%s",
            (leased,),
        )
        # Its upload is the second part of another purchase's receipt.
        db.execute(
            "update public.business_draft_sources set draft_id=%s,receipt_part=true"
            " where draft_id=%s",
            (draft[joined_to], draft[part]),
        )
        # Its draft asks whether it repeats another purchase. No draft names it.
        db.execute(
            "update public.financial_import_events"
            " set possible_duplicates=array[%s::uuid],attention='possible_duplicate' where id=%s",
            (draft[joined], draft[asking]),
        )
    by_head = {plain, other, leased, part, joined_to, asking}
    return by_head, {joined, several, unread, disconnected}


class Seeded(NamedTuple):
    """Every kind of receipt in one Business, and who reads it."""

    kinds: dict[str, str]
    #: The crafted uploads still read by their head, and those read whole.
    by_head: set[str]
    whole: set[str]
    #: The open receipt the owner has seen.
    seen: str
    #: The open twin of an accepted purchase, and of one joined into another.
    recorded_twin: str
    joined_twin: str
    #: The receipts of another person's own Business.
    elsewhere: set[str]
    #: The request headers of each person who reads.
    views: dict[str, dict]


def _seeded(rig, monkeypatch: pytest.MonkeyPatch) -> Seeded:  # noqa: ANN001
    owner = rig.alice.headers
    kinds = seed(rig, rig.alice, len(KINDS), workers=3)
    accepted = seed(rig, rig.alice, 10, first=ACCEPTED_AT, workers=3, kinds=(ACCEPTED,))
    recorded_twin, joined_twin = seed(rig, rig.alice, 2, first=TWINS_AT, kinds=(TWIN,))
    by_head, whole = _crafted(rig, list(accepted))
    elsewhere = seed(rig, rig.bob, 2, first=ELSEWHERE_AT, kinds=(ACCEPTED,))
    seen = next(receipt for receipt, kind in kinds.items() if kind == "purchase")
    cursor = rig.client.get(f"{API}/business/receipts/{seen}", headers=owner).json()
    marked = rig.client.post(
        f"{API}/business/receipts/{seen}/read",
        json={"completion_cursor": cursor["activity"]["completion_cursor"]},
        headers=owner,
    )
    assert marked.status_code == 200, marked.text
    with psycopg.connect(shared.DSN, autocommit=True) as db:
        db.execute(
            "update public.business_client_grants set capabilities=ARRAY['read'] where id=%s",
            (rig.grant_d,),
        )
    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file,
        "read_export_source",
        lambda *args, **kwargs: replace(
            read_export_source(*args, **kwargs), observed_at=reads.EXPORTED_AT
        ),
    )
    return Seeded(
        kinds,
        by_head,
        whole,
        seen,
        recorded_twin,
        joined_twin,
        set(elsewhere),
        {
            "the owner": owner,
            "a person who prepares": _as(rig.bob, rig.grant_a),
            "a person who only reads": _as(rig.dave, rig.grant_d),
        },
    )


def _agrees(rig, seeded: Seeded) -> None:  # noqa: ANN001
    still_open = {
        receipt for receipt, kind in seeded.kinds.items() if kind in ("purchase", "restored")
    }
    for person, headers in seeded.views.items():
        with _heads_read() as taken:
            from_heads = _answers(rig, headers)
        with whole_receipts():
            whole = _answers(rig, headers)
        for (method, path, params), head, body in zip(READS, from_heads, whole, strict=True):
            assert head == body, (person, method, path, params)
        assert taken and all(taken), person
        closed = {head.upload_id for head in taken[0].closed}
        assert seeded.by_head <= closed, person
        assert not closed & (seeded.whole | still_open), person
        assert not (closed | set(taken[0].whole)) & seeded.elsewhere, person
    # The other Business reads its own receipts by their heads, and no others.
    with _heads_read() as taken:
        own = _answers(rig, rig.bob.headers)
    with whole_receipts():
        assert own == _answers(rig, rig.bob.headers)
    assert {head.upload_id for head in taken[0].closed} == seeded.elsewhere

    (_, inbox), *_ = _answers(rig, seeded.views["the owner"])
    listed = {row["id"]: row for row in inbox["items"]}
    # The owner has seen one open receipt. Nobody else has seen any.
    assert not listed[seeded.seen]["activity"]["unread"]
    # The accepted purchase a twin repeats is found from its head. The one
    # joined into another record is no document, so its twin repeats nothing.
    assert listed[seeded.recorded_twin]["bandeja_group"]["reason"] == "duplicate"
    assert listed[seeded.joined_twin]["bandeja_group"]["reason"] != "duplicate"


def test_each_kind_of_receipt_answers_from_its_head_as_when_read_whole(
    rig,
    monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
) -> None:
    _agrees(rig, _seeded(rig, monkeypatch))
