from __future__ import annotations

import asyncio
import re
import threading
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

import pytest
from argus.api import business_receipt_activity
from argus.api.business_list_version import etag, stored_version
from argus.api.routers.business import list_receipts
from argus.domain.business.ledger import next_day_start
from argus.domain.business.list_version import (
    LIST_VERSION_TABLES,
    ListState,
    list_version,
    records_state,
)
from argus.domain.business.service import BusinessService
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ReceiptDetails,
)
from argus.domain.ingestion.email_intake.models import EmailDeliveryPart
from argus.domain.ingestion.email_intake.store import PostgresEmailStore
from psycopg import Connection
from starlette.requests import Request
from starlette.responses import Response

from tests import test_business_actions_postgres as shared
from tests import test_business_document_delete_postgres as deleting
from tests import test_business_reading_setting_postgres as reading
from tests import test_business_receipt_uploader_routes_postgres as uploading
from tests.business.test_business_api import RECEIPT
from tests.document_reads_support import read_receipt
from tests.ingestion.whatsapp_support import ALICE_PHONE
from tests.tax_id_support import business_rnc
from tests.test_business_receipt_views_postgres import _web
from tests.test_business_scope_switch_routes_postgres import API
from tests.test_business_spaces_migration_postgres import connection
from tests.test_financial_accounts_postgres import DSN

users = shared.users
actions = shared.actions
web = reading.web
phone = uploading.phone
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]


def _state(service, context, now: datetime) -> ListState:
    return records_state(
        service.authority.pool,
        space_id=str(context.actor.space_id),
        person_id=str(context.owner_id),
        now=now,
    )


def _mark(service, context) -> str:
    return _state(service, context, datetime.now(timezone.utc)).mark


def _version_at(service, context, now: datetime) -> str:
    state = _state(service, context, now)
    return list_version(
        state.mark,
        due_at=state.due_at,
        space_id=str(context.actor.space_id),
        person_id=str(context.owner_id),
        capabilities=("read",),
    )


NINE_AM = timedelta(hours=9)


def _tomorrow_morning() -> datetime:
    return next_day_start(datetime.now(timezone.utc)) + NINE_AM


class _Moves:
    """Each step must move the mark, and a second look must not."""

    def __init__(self, service, context) -> None:
        self.service, self.context = service, context
        self.seen = [_mark(service, context)]

    def after(self, step: str) -> None:
        mark = _mark(self.service, self.context)
        assert mark not in self.seen, f"{step} left the list version as it was"
        assert _mark(self.service, self.context) == mark, f"{step}: unstable"
        self.seen.append(mark)


def test_upload_and_a_finished_read_each_move_the_version(actions):
    service, context, _ = actions
    moves = _Moves(service, context)
    _, _, cid, _, web = deleting._unread(actions)
    moves.after("upload")
    draft = web.service.documents.store.draft(user_id=context.owner_id, connection_id=cid)
    web.service.documents._update(
        context.owner_id, draft, holder=None, status="needs_attention", error_code=None
    )
    moves.after("a read that finished")


def _leased(actions):
    _, _, cid, _, web = deleting._unread(actions)
    repo, holder = web.service.documents.hub.connections, str(uuid4())
    assert repo.lease(connection_id=cid, holder=holder, now=datetime.now(timezone.utc))
    return web, cid, holder


def _released(web, cid: str, holder: str) -> None:
    web.service.documents.hub.connections.release(connection_id=cid, holder=holder)


def _expired(web, cid: str, holder: str) -> None:
    with Connection.connect(DSN) as db:
        db.execute(
            "update public.financial_source_connections"
            " set lease_until = clock_timestamp() - interval '1 second' where id = %s",
            (cid,),
        )


def test_a_read_taking_the_lease_moves_the_version(actions):
    service, context, _ = actions
    _, _, cid, _, web = deleting._unread(actions)
    moves = _Moves(service, context)
    repo = web.service.documents.hub.connections
    assert repo.lease(connection_id=cid, holder=str(uuid4()), now=datetime.now(timezone.utc))
    moves.after("a read took the lease")


@pytest.mark.parametrize("end", [_released, _expired], ids=["released", "expired"])
def test_the_end_of_a_reads_lease_moves_the_version(actions, end):
    service, context, _ = actions
    web, cid, holder = _leased(actions)
    moves = _Moves(service, context)
    end(web, cid, holder)
    moves.after(f"a read's lease {end.__name__.strip('_')}")


def test_a_lease_changing_hands_moves_the_version_though_the_count_holds(actions):
    service, context, _ = actions
    web, first, holder = _leased(actions)
    with service.authority.pool.connection() as db:
        second = connection(db, context.owner_id, context.actor.space_id)
    moves = _Moves(service, context)
    _released(web, first, holder)
    repo = web.service.documents.hub.connections
    assert repo.lease(connection_id=second, holder=holder, now=datetime.now(timezone.utc))
    moves.after("the next read took over")


def test_the_read_storing_what_it_read_moves_the_version(actions, faker):
    service, context, _ = actions
    web, cid, holder = _leased(actions)
    moves = _Moves(service, context)
    batch = ExtractionBatch(candidates=(), receipt=ReceiptDetails(merchant=faker.company()))
    assert web.service.documents.store.save(
        user_id=context.owner_id,
        connection_id=cid,
        holder=holder,
        now=datetime.now(timezone.utc),
        batch=batch,
    )
    moves.after("the read stored what it read")


def test_a_stored_file_becoming_available_moves_the_version(actions, faker):
    service, context, _ = actions
    web = _web(service, context)
    content = faker.binary(length=64)
    now = datetime.now(timezone.utc)
    with service.authority.pool.connection() as db:
        cid = connection(db, context.owner_id, context.actor.space_id)
    draft = DocumentDraft(
        connection_id=cid,
        filename=faker.file_name(extension="png"),
        media_type="image/png",
        sha256=sha256(content).hexdigest(),
        size_bytes=len(content),
        consent=False,
        created_at=now,
        updated_at=now,
    )
    looked: list[_Moves] = []
    assert web.service.documents.store.capture(
        user_id=context.owner_id,
        draft=draft,
        content=content,
        on_capture=lambda *_: looked.append(_Moves(service, context)),
    )
    looked[0].after("the stored file became available")


def test_an_email_part_naming_its_receipt_moves_the_version(actions, faker):
    service, context, grant = actions
    _, _, cid, _, _ = deleting._unread(actions)
    store = PostgresEmailStore(service.authority.pool)
    route = store.create_route(
        recipient=f"{faker.user_name()}-{uuid4().hex[:8]}@recibos.example.test",
        space_id=str(context.actor.space_id),
        principal_id=context.owner_id,
        granted_by=str(context.actor.actor_id),
        grant_id=str(grant),
    )
    delivery = store.enqueue(
        "resend",
        str(uuid4()),
        (route.recipient,),
        route_id=route.id,
        space_id=route.space_id,
        principal_id=route.principal_id,
    )
    claimed = store.claim(delivery_id=delivery.id)
    moves = _Moves(service, context)
    store.put_part(
        claimed,
        EmailDeliveryPart(
            "receipt", faker.file_name(extension="png"), "image/png", "captured", cid, None
        ),
    )
    moves.after("an email part named its receipt")


@reading.pytestmark
@pytest.mark.parametrize("late_match", (False, True))
def test_a_whatsapp_resend_of_an_uploaded_receipt_stays_private(
    web, phone, faker, monkeypatch, late_match
):
    receipts, content = f"{API}/business/receipts", RECEIPT + faker.binary(length=16)
    with Connection.connect(DSN) as db:
        db.execute(
            "update public.spaces set business_rnc = %s, business_tax_id_type = 'rnc'"
            " where id = %s",
            (business_rnc(), web.alice.space_id),
        )
    assert reading._reading(web, True).status_code == 200
    uploaded = reading._upload(web, content)
    assert uploaded.status_code == 200
    target = uploaded.json()["id"]
    assert web.documents.store.get(user_id=web.alice.id, connection_id=target) is not None
    saved_job = web.documents.store.job(user_id=web.alice.id, connection_id=target)
    before = web.client.get(receipts, headers=web.alice.headers)
    before_arrival = before.headers["etag"]
    before_rows = before.json()["items"]
    assert [(row["id"], row["channel"]) for row in before_rows] == [(target, "web")]

    def registros():
        response = web.client.post(
            f"{API}/business/reports/query", json={}, headers=web.alice.headers
        )
        assert response.status_code == 200
        answer = response.json()
        del answer["captured_at"]  # Time of the report request, not a record fact.
        return answer

    before_report = registros()

    def assert_unchanged():
        response = web.client.get(
            receipts, headers={**web.alice.headers, "If-None-Match": before_arrival}
        )
        assert response.status_code == 304, "the private arrival changed the Business list"

    if late_match:
        store_type = type(web.documents.store)
        with monkeypatch.context() as patch:
            patch.setattr(store_type, "saved_hash", lambda *args: None)
            source = phone(ALICE_PHONE, content, before_download=assert_unchanged)
        assert source != target
        assert_unchanged()
        assert asyncio.run(read_receipt(web.documents, web.alice.id, source)) == "prepared"
    else:
        source = phone(ALICE_PHONE, content, before_download=assert_unchanged)
        assert source == target
    assert web.documents.store.job(user_id=web.alice.id, connection_id=target) == saved_job
    assert web.documents.extractor.calls == [target]
    assert_unchanged()
    again = web.client.get(receipts, headers=web.alice.headers)
    assert again.json() == before.json()
    assert registros() == before_report


def test_approve_delete_restore_and_purge_each_move_the_version(actions):
    service, context, _ = actions
    moves = _Moves(service, context)
    draft_id = deleting._captured_purchase(service, context)
    moves.after("a typed note")
    deleting._captured_purchase(service, context, approve=True)
    moves.after("approve")
    client = deleting._client(service, context)
    for action in ("delete", "restore", "delete", "purge"):
        assert deleting._act(client, draft_id, action).status_code == 200
        moves.after(action)


def test_a_finished_bridge_read_moves_the_version(actions):
    service, context, _ = actions
    before = _mark(service, context)
    deleting._ready(actions)
    assert _mark(service, context) != before


def test_one_person_seeing_a_receipt_moves_only_their_version(actions, users):
    service, context, cid, _, web = deleting._ready(actions)
    other = lambda: records_state(  # noqa: E731
        service.authority.pool,
        space_id=str(context.actor.space_id),
        person_id=users["other"],
        now=datetime.now(timezone.utc),
    ).mark
    mine, theirs = _mark(service, context), other()
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into public.business_receipt_read_states"
            "(space_id,person_id,connection_id,completion_cursor) values (%s,%s,%s,%s)",
            (context.actor.space_id, context.owner_id, cid, "0" * 64),
        )
    assert _mark(service, context) != mine
    assert other() == theirs


def test_another_business_never_moves_this_one(actions, users):
    service, context, _ = actions
    elsewhere = lambda: records_state(  # noqa: E731
        service.authority.pool,
        space_id=str(uuid4()),
        person_id=users["owner"],
        now=datetime.now(timezone.utc),
    ).mark
    before = elsewhere()
    deleting._captured_purchase(service, context)
    assert elsewhere() == before


def test_the_version_holds_across_five_minutes_while_nothing_is_due(actions):
    service, context, _ = actions
    deleting._ready(actions)
    at = _tomorrow_morning()
    later = at + timedelta(minutes=5, seconds=1)
    assert next_day_start(later) == next_day_start(at)
    assert _state(service, context, at).due_at == next_day_start(at)
    assert _version_at(service, context, later) == _version_at(service, context, at)


def test_the_version_changes_when_the_business_day_turns(actions):
    service, context, _ = actions
    midnight = next_day_start(_tomorrow_morning())
    before = _version_at(service, context, midnight - timedelta(seconds=1))
    assert _version_at(service, context, midnight) != before
    assert _state(service, context, midnight).due_at == midnight + timedelta(days=1)


def test_a_grant_that_expires_is_due_and_moves_the_version_when_it_does(actions, users):
    service, context, _ = actions
    at = _tomorrow_morning()
    ends = at + timedelta(hours=1)
    assert next_day_start(ends) == next_day_start(at)
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into public.business_client_grants"
            "(space_id,grantee_id,issuer_id,capabilities,expires_at) values (%s,%s,%s,%s,%s)",
            (context.actor.space_id, users["other"], users["owner"], ["read"], ends),
        )
    assert _state(service, context, at).due_at == ends
    held = _version_at(service, context, at)
    assert _version_at(service, context, ends - timedelta(seconds=1)) == held
    assert _version_at(service, context, ends) != held


def _member(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "insert into public.business_client_grants(space_id,grantee_id,issuer_id,capabilities)"
        " values (%s,%s,%s,%s)",
        (space, users["other"], users["owner"], ["read"]),
    )


def _revoked(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "update public.business_client_grants set revoked_at = clock_timestamp()"
        " where space_id = %s and grantee_id = %s",
        (space, users["other"]),
    )


def _removed(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "delete from public.business_client_grants where space_id = %s and grantee_id = %s",
        (space, users["other"]),
    )


def _renamed(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "update public.profiles set display_name = %s where id = %s",
        (faker.name(), users["other"]),
    )


def _email_changed(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "update auth.users set email = %s where id = %s",
        (f"{uuid4().hex[:12]}@example.test", users["other"]),
    )


def _account(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "insert into public.financial_accounts(user_id,type,currency,owner_space_id)"
        " values (%s,'checking','DOP',%s)",
        (users["owner"], space),
    )


def _account_archived(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "update public.financial_accounts set archived = true where owner_space_id = %s",
        (space,),
    )


def _numbered(db: Connection, space: str, users, faker) -> None:
    db.execute(
        "update public.spaces set business_rnc = %s, business_tax_id_type = 'rnc'"
        " where id = %s",
        (business_rnc(), space),
    )


@pytest.mark.parametrize(
    ("before", "write"),
    [
        (None, _member),
        (_member, _revoked),
        (_member, _removed),
        (_member, _renamed),
        (_member, _email_changed),
        (None, _account),
        (_account, _account_archived),
        (None, _numbered),
    ],
    ids=[
        "a member added",
        "a member revoked",
        "a member removed",
        "a member renamed",
        "a member's email changed",
        "a Business account added",
        "a Business account archived",
        "the Business's number set",
    ],
)
def test_who_and_what_the_rows_name_moves_the_version_at_one_instant(
    actions, users, faker, before, write
):
    service, context, _ = actions
    space, at = str(context.actor.space_id), _tomorrow_morning()
    if before:
        with Connection.connect(DSN) as db:
            before(db, space, users, faker)
    held = _version_at(service, context, at)
    with Connection.connect(DSN) as db:
        write(db, space, users, faker)
    assert _version_at(service, context, at) != held, "the list version stood still"


def test_a_deleted_documents_restore_window_end_is_due(actions):
    service, context, _ = actions
    draft_id = deleting._captured_purchase(service, context)
    client = deleting._client(service, context)
    assert deleting._act(client, draft_id, "delete").status_code == 200
    with service.authority.pool.connection() as db:
        deleted = db.execute(
            "select (resolution->'deleted'->>'at')::timestamptz"
            " from public.financial_import_events where id = %s",
            (draft_id,),
        ).fetchone()[0]
    ends = deleted + timedelta(days=7)
    just_before = ends - timedelta(seconds=1)
    assert _state(service, context, just_before).due_at == ends
    held = _version_at(service, context, just_before)
    assert _version_at(service, context, ends) != held


def _request(version: str | None = None) -> Request:
    headers = [(b"if-none-match", version.encode())] if version else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_the_receipts_route_answers_no_change_from_the_stored_version(actions):
    service, context, cid, _, web = deleting._ready(actions)
    held = etag(stored_version(web).version)

    same = list_receipts(_request(held), Response(), "inbox", held, web)
    assert (same.status_code, same.body, same.headers["etag"]) == (304, b"", held)

    deleting._captured_purchase(service, context)
    fresh = Response()
    page = list_receipts(_request(held), fresh, "inbox", held, web)
    assert [item["id"] for item in page["items"]] == [cid]
    assert fresh.headers["etag"] not in (held, "")
    assert page["due_at"] == stored_version(web).due_at


def _uploaded_meanwhile(web) -> list[str]:  # noqa: ANN001
    """Another receipt, saved by a write of its own while the caller waits.
    Empty when that write did not finish."""

    saved: list[str] = []

    def upload() -> None:
        receipt = asyncio.run(
            web.service.upload(
                web.scope,
                content=RECEIPT + b"\x41",
                filename="otro.png",
                media_type="image/png",
                consent=False,
            )
        )
        saved.append(receipt.id)

    writer = threading.Thread(target=upload, daemon=True)
    writer.start()
    writer.join(15)
    return list(saved)


#: A step of the list, and whether a write that lands just before it is in
#: the rows of that same answer.
MEANWHILE = {
    "before the rows": (business_receipt_activity, "receipts_now", True),
    "between the events and the documents": (BusinessService, "uploads", False),
    "inside the read": (business_receipt_activity, "note_counts", False),
}


@pytest.mark.parametrize("moment", MEANWHILE)
def test_a_write_while_the_list_is_built_shows_on_the_next_check(
    actions, monkeypatch: pytest.MonkeyPatch, moment: str
):
    """The version is read before the rows, and the rows from one snapshot. A
    write that commits after the version is read does not wait for the list,
    and the next check shows it: the list never answers "no change" about a
    receipt the person has not been sent."""

    _, _, cid, _, web = deleting._ready(actions)
    owner, name, in_the_rows = MEANWHILE[moment]
    step = getattr(owner, name)
    written: list[str] = []

    def write_first(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        monkeypatch.setattr(owner, name, step)
        written.extend(_uploaded_meanwhile(web))
        return step(*args, **kwargs)

    monkeypatch.setattr(owner, name, write_first)
    first = Response()
    sent = list_receipts(_request(), first, "all", None, web)
    assert written, "the write waited for the list"
    held = first.headers["etag"]
    checked = list_receipts(_request(held), Response(), "all", held, web)
    shown = sent if isinstance(checked, Response) else checked
    assert {item["id"] for item in shown["items"]} == {cid, *written}
    assert ({item["id"] for item in sent["items"]} == {cid, *written}) == in_the_rows


def test_a_receipt_that_closes_or_reopens_shows_on_the_next_inbox_check(actions):
    service, context, cid, draft, web = deleting._ready(actions)
    client = deleting._client(service, context)

    def checked(held: str | None) -> tuple[dict, str]:
        answer = Response()
        page = list_receipts(_request(held), answer, "inbox", held, web)
        assert not isinstance(page, Response), "the list answered no change"
        return page, answer.headers["etag"]

    page, held = checked(None)
    for action, listed, deleted in (
        (None, [cid], 0),
        ("delete", [], 1),
        ("restore", [cid], 0),
    ):
        if action:
            assert deleting._act(client, draft, action).status_code == 200
            page, held = checked(held)
        assert [item["id"] for item in page["items"]] == listed, action
        assert page["activity"]["pending_review_count"] == len(listed), action
        assert page["activity"]["bandeja_eliminados_count"] == deleted, action
        same = list_receipts(_request(held), Response(), "inbox", held, web)
        assert isinstance(same, Response) and same.status_code == 304, action


def test_the_statement_reads_only_the_tables_it_names():
    from argus.domain.business import list_version as owner

    read = r"\b(?:from|join)\s+(\S+)"
    all_tables = set(re.findall(read, owner._WITH_RECEIPT_DOCUMENTS))
    assert all_tables == set(LIST_VERSION_TABLES)
    assert set(re.findall(read, owner._STATEMENT)) == all_tables - {
        "public.business_receipt_documents",
        "public.business_receipt_document_read_states",
    }
