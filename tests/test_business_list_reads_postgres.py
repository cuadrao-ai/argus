"""Over HTTP, on the real app, Auth and Postgres: the receipt list, its counts,
a receipt, Inicio, the month close and the export preview take the same number
of statements however many receipts the Business holds, and answer exactly as
the reads they replaced: every field, the money to the cent, the same order
and the same list version. A read of the whole Business hands its stored rows
down, and whoever reads under it answers from them as from the database."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import count
from typing import NamedTuple
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.domain.business import reporting_file
from argus.domain.business.actions.fiscal import (
    COMPROBANTE_FACTS_SQL,
    Twin,
    comprobante_identity,
    same_comprobante,
)
from argus.domain.business.contracts.deletion import (
    PURGE_AFTER,
    DeletedDocument,
    DeletingActor,
    PreviousDocumentState,
)
from argus.domain.business.service import BusinessService
from argus.domain.business.transactions import transaction
from argus.domain.ingestion.email_intake.store import email_connection_standing
from argus.domain.ingestion.receipt_review import RECEIPT_EVENT_STATES
from argus.domain.ingestion.reconcile.model import ListedDocument
from psycopg.types.json import Jsonb

from tests import business_production_switches as switches
from tests import test_business_actions_postgres as acting
from tests import test_business_listos_postgres as listos
from tests import test_financial_accounts_postgres as shared
from tests.business.test_business_api import RECEIPT
from tests.business_list_mix import KINDS, MONTH, MixStub, _dossier, seed
from tests.business_list_old_path import each_reads_its_own, old_path, previous_size_path
from tests.test_business_scope_switch_routes_postgres import API, _as
from tests.test_business_spaces_migration_postgres import space

pytestmark = listos.pytestmark
people = listos.people
listos_rig = listos.rig
users = acting.users
actions = acting.actions
production_env = switches.production_env
production_rig = switches.production_rig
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
#: The reads that also place each open draft in the Bandeja.
PLACING = ("/business/receipts", "/business/receipt-activity", "/business/overview")
#: The statements placing them sends only under rows of its own: one for the
#: open drafts and one for their comprobantes.
PLACED_FROM_THE_HAND = 2


class Standing(NamedTuple):
    """How a document stands, and whether it still holds its comprobante."""

    state: str
    #: What its resolution holds beside its facts.
    marked: Callable[[], dict]
    holds: bool
    listed: bool = True


class Writing(NamedTuple):
    """How a document writes a number, and whether that is the comprobante of
    a purchase from ``listos.SUPPLIER`` with that number in the Business asked.
    ``same`` is None where ``comprobante_identity`` says so."""

    facts: Callable[[str], dict]
    same: bool | None
    here: bool = True


def _facts(
    number: str | None,
    *,
    rnc: str = listos.SUPPLIER,
    kind: str = "expense",
    under: str = "ncf",
) -> dict:
    known = {"state": "known"}
    return {
        "kind": {**known, "value": kind},
        "fiscal": {"rnc": {**known, "value": rnc}, under: {**known, "value": number}},
    }


def _deleted(previous: str, ago: timedelta) -> dict:
    marker = DeletedDocument(
        at=datetime.now(timezone.utc) - ago,
        actor=DeletingActor(actor_id=uuid4()),
        key=str(uuid4()),
        previous_state=PreviousDocumentState(state=previous, group=None),
    )
    return {"deleted": marker.stored()}


STANDINGS = (
    Standing("open", dict, True),
    Standing("accepting", dict, True),
    Standing("accepted", dict, True),
    Standing("dismissed", lambda: _deleted("accepted", timedelta(days=1)), True),
    Standing(
        "dismissed", lambda: _deleted("accepted", PURGE_AFTER + timedelta(days=1)), False
    ),
    Standing("dismissed", lambda: _deleted("open", timedelta(days=1)), False),
    Standing("open", lambda: {"joined_into": str(uuid4())}, False, listed=False),
)
WRITINGS = (
    Writing(_facts, True),
    Writing(lambda number: _facts(f" {number.lower()}\t"), True),
    # The stored column trims no vertical tab, so only the raw text holds this one.
    Writing(lambda number: _facts(f"\x0b{number}"), True),
    Writing(lambda number: _facts(f"{number}9"), False),
    Writing(lambda number: _facts(number, rnc=listos.OTHER_SUPPLIER), False),
    Writing(lambda number: _facts(number, kind="income"), False),
    Writing(_facts, False, here=False),
    # No fiscal part, no number, an empty one, and a number and an RNC as a
    # read may store them.
    Writing(lambda number: {"kind": _facts(number)["kind"]}, None),
    Writing(lambda number: _facts(None), None),
    Writing(lambda number: _facts(""), None),
    Writing(lambda number: _facts(f"  {number}  ", rnc=f" {listos.SUPPLIER} "), None),
    Writing(lambda number: _facts(number.lower(), under="ecf"), None),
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


@contextmanager
def _hand_lacks(draft_id: str) -> Iterator[None]:
    """The rows a read of the whole Business hands down lack this draft, as
    when it was linked after they were read."""

    def lacking(loaded):  # noqa: ANN001, ANN202
        def read(self, scope, **kwargs):  # noqa: ANN001, ANN202
            receipts, rows = loaded(self, scope, **kwargs)
            if rows.heads is not None and draft_id in rows.heads.unread:
                # The date reader deliberately has no full event for this head.
                assert draft_id not in rows.events
                return receipts, rows
            events = {key: event for key, event in rows.events.items() if key != draft_id}
            assert len(events) < len(rows.events), draft_id
            return receipts, replace(rows, events=events)

        return read

    with pytest.MonkeyPatch.context() as patch:
        for name in ("stored_receipts", "open_receipts"):
            patch.setattr(BusinessService, name, lacking(getattr(BusinessService, name)))
        yield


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
    twin = next(receipt for receipt, kind in kinds.items() if kind == "repeat")
    for headers in (rig.alice.headers, _as(rig.bob, rig.grant_a)):
        batched = _answers(rig, receipts, headers)
        with old_path():
            before = _answers(rig, receipts, headers)
        assert batched == before
        with _hand_lacks(_dossier(rig, rig.alice, twin)["draft_id"]):
            assert _answers(rig, receipts, headers) == batched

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
    with each_reads_its_own():
        own = _statements(rig, monkeypatch)
    saved = {read: own[read] - sent for read, sent in fewer.items()}
    assert min(saved.values()) >= 0, saved
    assert all(
        saved[read] >= PLACED_FROM_THE_HAND for read in saved if read.split()[1] in PLACING
    ), saved
    with old_path():
        fewer_before = _statements(rig, monkeypatch)
    seed(rig, rig.alice, len(KINDS), first=len(KINDS) + 1, workers=3)
    assert _statements(rig, monkeypatch) == fewer
    with old_path():
        more_before = _statements(rig, monkeypatch)
    assert all(more_before[read] > fewer_before[read] for read in fewer_before)


@pytest.mark.parametrize("mixed,accepted", [(20, 0), (100, 0), (20, 30)])
def test_the_seven_size_calls_answer_as_the_previous_path(production_rig, monkeypatch, mixed, accepted):
    rig = production_rig
    from tests.business_accept_support import accepting
    from tests.business_list_mix import _read
    from tests.business_statement_scaling import PURCHASES
    from tests.tax_id_support import business_rnc
    from tests.test_business_read_size_postgres import PRINTED, printed
    from tests.test_business_request_statements_postgres import written

    owner = rig.alice.headers
    # Setup's first-document answer is false before any upload.
    empty = _answer(rig, "GET", "/business/setup", {}, owner)
    with previous_size_path():
        assert _answer(rig, "GET", "/business/setup", {}, owner) == empty

    seed(rig, rig.alice, mixed, workers=3, kinds=PRINTED)
    seed(rig, rig.alice, accepted, first=mixed+1, workers=3, kinds=PRINTED[1:2])
    added = rig.client.post(
        f"{API}/business/accounts", headers=written(rig),
        json={"nickname": "Caja de prueba", "type": "cash", "currency": "DOP"},
    )
    assert added.status_code in (200, 201), added.text
    read_export_source = reporting_file.read_export_source
    monkeypatch.setattr(
        reporting_file, "read_export_source",
        lambda *args, **kwargs: replace(read_export_source(*args, **kwargs), observed_at=EXPORTED_AT),
    )
    reads = (
        ("GET", "/business/workspace", {}),
        ("GET", "/business/setup", {}),
        ("GET", "/business/overview", MONTH),
        ("GET", "/business/search", {"q": "FERRETERIA"}),
        ("GET", "/business/search", {"q": "no match"}),
        ("POST", "/business/reports/export/preview", {"report": PURCHASES}),
    )

    head = [_answer(rig, *read, owner) for read in reads]
    with previous_size_path():
        assert [_answer(rig, *read, owner) for read in reads] == head

    # An identical idempotency key returns the same approval and the same
    # post-write counts from the two paths against the very same stored receipt.
    fresh = _read(rig, rig.alice, 321, lambda i, d: {"items": printed(i)})
    draft = _dossier(rig, rig.alice, fresh)
    approval = f"{API}/business/drafts/{draft['draft_id']}/approve"
    headers = written(rig)
    body = accepting(draft, draft["approval_action"])
    result = rig.client.post(approval, json=body, headers=headers)
    assert result.status_code == 200, result.text
    with previous_size_path():
        old = rig.client.post(approval, json=body, headers=headers)
    assert old.status_code == 200, old.text
    assert result.json() == old.json()

    # Recheck a synthetic first RNC that matches no issuer. Clear it between
    # runs so both execute the first-registration path, not its replay.
    profile = rig.client.get(f"{API}/business/fiscal-profile", headers=owner).json()
    assert profile["tax_id"] is None
    rnc = {"type": "rnc", "value": business_rnc()}
    changed = {"name": profile["name"], "previous_name": profile["name"], "tax_id": rnc, "previous_tax_id": None}
    path = f"{API}/business/fiscal-profile"
    after = rig.client.patch(path, json=changed, headers=written(rig))
    assert after.status_code == 200, after.text
    assert after.json()["retyped_drafts"] == 0
    cleared = rig.client.patch(path, json={**changed, "tax_id": None, "previous_tax_id": rnc}, headers=written(rig))
    assert cleared.status_code == 200, cleared.text
    with previous_size_path():
        before = rig.client.patch(path, json=changed, headers=written(rig))
    assert before.status_code == 200, before.text
    assert after.json() == before.json()


def test_handed_documents_are_the_comprobantes_the_database_finds(actions, faker) -> None:
    """Every standing against every writing of one number, each pair on a
    number of its own, then one number on three documents."""

    service, context, _ = actions
    owner, own = context.owner_id, str(context.actor.space_id)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    made = (start + timedelta(minutes=minute) for minute in count())
    expected: dict[str, tuple[Twin, ...]] = {}
    with service.authority.pool.connection() as db:
        elsewhere = space(db, owner)

        def document(standing: Standing, facts: dict, here: bool = True) -> str:
            key, at = str(uuid4()), next(made)
            db.execute(
                "insert into public.financial_import_events (id,user_id,owner_space_id,"
                "state,evidence,resolution,activity_id,created_at,updated_at,version)"
                " values (%s,%s,%s,%s,'transaction',%s,%s,%s,%s,1)",
                (
                    key,
                    owner,
                    own if here else elsewhere,
                    standing.state,
                    Jsonb(
                        {
                            "business": {"schema_version": "1", "facts": facts},
                            **standing.marked(),
                        }
                    ),
                    str(uuid4()) if standing.state == "accepted" else None,
                    at,
                    at,
                ),
            )
            return key

        for standing in STANDINGS:
            for writing in WRITINGS:
                number = faker.unique.numerify("B01########")
                asked = document(STANDINGS[0], _facts(number))
                other = document(standing, writing.facts(number), writing.here)
                same = writing.same
                if same is None:
                    same = comprobante_identity(writing.facts(number)) == (
                        comprobante_identity(_facts(number))
                    )
                if not (same and writing.here):
                    continue
                if standing.holds:
                    expected[asked] = (Twin(UUID(other), standing.state != "open"),)
                if standing.listed:
                    expected[other] = (Twin(UUID(asked), False),)
        number = faker.unique.numerify("B01########")
        three = [
            (standing, document(standing, _facts(number)))
            for standing in (STANDINGS[0], *STANDINGS[2:4])
        ]
        for key in (key for _, key in three):
            expected[key] = tuple(
                Twin(UUID(other), standing.state != "open")
                for standing, other in three
                if other != key
            )
    with transaction(service.authority, context) as tx:
        every = tx.imports.events(RECEIPT_EVENT_STATES)
        drafts = {event.id: event.resolution["business"]["facts"] for event in every}
        queried = same_comprobante(tx, drafts)
        whole = [event.document for event in every]
        # Each document as a read of the heads holds it.
        narrow = [
            ListedDocument(
                str(row["id"]), row["state"], row["created_at"], row["deleted"], row["facts"]
            )
            for row in tx.rows(
                "select e.id,e.state,e.created_at,e.resolution->'deleted' as deleted,"
                f"{COMPROBANTE_FACTS_SQL} as facts from public.financial_import_events e"
                " where e.owner_space_id=%s and e.id=any(%s::uuid[]) order by e.created_at,e.id",
                (own, [event.id for event in every]),
            )
        ]
        handed = same_comprobante(tx, drafts, whole)
        from_heads = same_comprobante(tx, drafts, narrow)
    assert [comprobante_identity(document.facts) for document in narrow] == [
        comprobante_identity(document.facts) for document in whole
    ]
    assert [(document.id, document.state, document.deleted) for document in narrow] == [
        (document.id, document.state, document.deleted) for document in whole
    ]
    assert handed == queried
    assert from_heads == queried
    assert queried == expected
