"""The bell's WhatsApp held-files notice over a disposable database."""

import asyncio
import random
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from argus.domain.ingestion.documents.objects import InMemorySourceObjects
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from faker import Faker
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")
fake = Faker()
START = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def pool():
    with ConnectionPool(shared.DSN, min_size=0, max_size=4) as pool:
        yield pool


@pytest.fixture
def people(pool):
    sender, other = fake.uuid4(), fake.uuid4()
    with pool.connection() as db:
        db.execute("insert into auth.users(id) values(%s),(%s)", (sender, other))
    try:
        yield sender, other
    finally:
        with pool.connection() as db:
            db.execute("delete from auth.users where id in (%s,%s)", (sender, other))


@pytest.fixture
def documents(pool):
    """The documents service the bell reads the held files through."""

    return SimpleNamespace(
        store=PostgresDocumentStore(pool, InMemorySourceObjects()),
        hub=SimpleNamespace(clock=lambda: datetime.now(timezone.utc)),
    )


@pytest.fixture
def bell(pool, documents, monkeypatch):
    """The bell's routes over Postgres, with WhatsApp receiving switched by the test."""

    from argus.api import business_notifications as api
    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.routers.business_notifications import router
    from argus.domain.business.access import PostgresAccessStore
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setattr(api, "business_access", lambda: PostgresAccessStore(pool))
    monkeypatch.setattr(api, "documents_service", lambda: documents)
    whatsapp = {"on": True}
    monkeypatch.setattr(api, "whatsapp_receiving_available", lambda: whatsapp["on"])
    person = {"id": ""}
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        person["id"], None
    )
    with TestClient(app) as client:

        def as_person(person_id: str) -> TestClient:
            person["id"] = person_id
            return client

        yield SimpleNamespace(as_person=as_person, whatsapp=whatsapp)


def hold(pool, user_id: str, minutes: int) -> str:
    with pool.connection() as db:
        (held_id,) = db.execute(
            "insert into public.whatsapp_held_files"
            "(user_id,sender_link_id,provider_message_key,connection_id,reason,held_at)"
            " values(%s,%s,%s,%s,%s,%s) returning id::text",
            (
                user_id,
                fake.uuid4(),
                fake.binary(length=32),
                fake.uuid4(),
                fake.random_element(["no_buyer_rnc", "no_match", "read_failed"]),
                START + timedelta(minutes=minutes),
            ),
        ).fetchone()
    return held_id


def assign(pool, held_id: str, minutes: int) -> None:
    with pool.connection() as db:
        db.execute(
            "update public.whatsapp_held_files set state='assigned',"
            "assigned_space_id=%s,assigned_connection_id=%s,settled_at=%s where id=%s",
            (fake.uuid4(), fake.uuid4(), START + timedelta(minutes=minutes), held_id),
        )


def expire(pool, held_id: str, minutes: int) -> None:
    with pool.connection() as db:
        db.execute(
            "update public.whatsapp_held_files set state='expired',settled_at=%s where id=%s",
            (START + timedelta(minutes=minutes), held_id),
        )


def held_notice(newest_id: str, count: int, unread: bool) -> dict:
    return {
        "id": newest_id,
        "kind": "whatsapp_files_waiting",
        "count": count,
        "unread": unread,
    }


def test_the_sender_alone_sees_the_held_count_until_nothing_waits(pool, people, bell):
    sender, other = people
    files = [hold(pool, sender, minutes) for minutes in (0, 2, 4)]
    mine = bell.as_person(sender)
    assert mine.get("/notifications").json() == {
        "items": [held_notice(files[2], 3, True)],
        "unread_count": 1,
    }
    assert bell.as_person(other).get("/notifications").json() == {
        "items": [],
        "unread_count": 0,
    }

    mine = bell.as_person(sender)
    for updated in (1, 0):
        assert mine.post("/notifications/read", json={"ids": [files[2]]}).json() == {
            "updated": updated
        }
    assign(pool, files[2], 7)
    expire(pool, files[0], 8)
    assert mine.get("/notifications").json() == {
        "items": [held_notice(files[1], 1, False)],
        "unread_count": 0,
    }
    assign(pool, files[1], 9)
    assert mine.get("/notifications").json() == {"items": [], "unread_count": 0}

    again = hold(pool, sender, 30)
    assert mine.get("/notifications").json() == {
        "items": [held_notice(again, 1, True)],
        "unread_count": 1,
    }
    assert bell.as_person(other).post(
        "/notifications/read", json={"ids": [again]}
    ).json() == {"updated": 0}
    assert bell.as_person(sender).get("/notifications").json()["unread_count"] == 1


def test_only_a_file_that_arrives_after_the_reading_makes_the_notice_unread_again(
    pool, people, bell
):
    sender, other = people
    files = [hold(pool, sender, minutes) for minutes in (0, 2, 4, 6)]
    mine = bell.as_person(sender)

    def shown() -> tuple[int, bool] | None:
        body = mine.get("/notifications").json()
        assert body["unread_count"] == sum(item["unread"] for item in body["items"])
        return next(((item["count"], item["unread"]) for item in body["items"]), None)

    def read() -> int:
        ids = [item["id"] for item in mine.get("/notifications").json()["items"]]
        return mine.post("/notifications/read", json={"ids": ids}).json()["updated"]

    assert shown() == (4, True)
    assert (read(), read()) == (1, 0)
    assert shown() == (4, False)

    seen = files[-1]
    files.append(hold(pool, sender, 8))
    assert shown() == (5, True)
    assert mine.post("/notifications/read", json={"ids": [seen]}).json() == {"updated": 0}
    assert shown() == (5, True)
    assert read() == 1
    assert shown() == (5, False)

    assign(pool, files[1], 9)
    assert shown() == (4, False)
    expire(pool, files[0], 10)
    assert shown() == (3, False)
    assign(pool, files[4], 11)
    assert shown() == (2, False)

    hold(pool, other, 12)
    assert shown() == (2, False)
    assign(pool, files[2], 13)
    expire(pool, files[3], 14)
    assert shown() is None

    hold(pool, sender, 30)
    assert shown() == (1, True)


@pytest.mark.parametrize("transition", ["retry", "assign", "expire"])
def test_read_mark_outlives_the_file_it_named(pool, people, bell, transition):
    from argus.domain.business.contracts.deletion import PURGE_AFTER
    from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles
    from argus.domain.owner_scope import PERSONAL

    from workflows.document_job import postgres_documents_service

    sender, _ = people
    older = hold(pool, sender, 0)
    marked_at = START + timedelta(minutes=5)
    service = postgres_documents_service(pool, InMemorySourceObjects())
    service.hub.clock = lambda: marked_at
    files = PostgresHeldFiles(service.store)
    captured = asyncio.run(
        service.upload(
            user_id=sender,
            content=b"%PDF-" + fake.binary(length=32),
            filename="notice-proof.pdf",
            media_type="application/pdf",
            consent=True,
            scope=PERSONAL,
            on_capture=files.capture(
                user_id=sender,
                sender_link_id=fake.uuid4(),
                provider_message_key=fake.binary(length=32),
                reason="held_read_cap" if transition == "retry" else "no_match",
                now=marked_at,
            ),
        )
    )
    marked = next(
        row.id for row in files.list_for_user(sender)
        if row.connection_id == captured.connection_id
    )
    mine = bell.as_person(sender)
    assert mine.post("/notifications/read", json={"ids": [marked]}).json() == {"updated": 1}
    now = marked_at + PURGE_AFTER
    if transition == "retry":
        with pool.connection() as db:
            assert files.requeue(db, sender, captured.connection_id)
    elif transition == "assign":
        assert files.settle(
            user_id=sender, held_id=marked, business_id=fake.uuid4(),
            connection_id=fake.uuid4(), now=now,
        )
    else:
        assert files.expire(marked, now, user_id=sender)

    def older_stays_read():
        response = mine.get("/notifications")
        assert response.status_code == 200
        assert response.json() == {
            "items": [held_notice(older, 1, False)],
            "unread_count": 0,
        }

    older_stays_read()
    if transition == "retry":
        with pool.connection() as db:
            files.set_reason(db, sender, captured.connection_id, "no_match", now)
        assert mine.get("/notifications").json() == {
            "items": [held_notice(marked, 2, True)],
            "unread_count": 1,
        }
    # Removing the named row entirely cannot erase the older files' read state.
    with pool.connection() as db:
        db.execute("delete from public.whatsapp_held_files where id=%s", (marked,))
    older_stays_read()


@pytest.mark.parametrize("apart", [5, 0], ids=["a_later_minute", "the_same_instant"])
def test_a_late_reading_of_an_older_file_does_not_move_the_mark_back(
    pool, people, bell, apart
):
    from argus.domain.business.notifications.held import waiting_run
    from argus.domain.business.notifications.inbox import mark_read
    from argus.domain.business.notifications.store import PostgresNotificationStore
    from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles

    sender, _ = people
    files_of = PostgresHeldFiles(PostgresDocumentStore(pool, InMemorySourceObjects()))
    store = PostgresNotificationStore(pool)
    mine = bell.as_person(sender)
    (_, older), (later, newer) = sorted(
        (minutes, hold(pool, sender, minutes)) for minutes in (0, apart)
    )
    # What a request that started before the newer file arrived still holds.
    before = waiting_run(
        [file for file in files_of.list_for_user(sender) if file.id == older]
    )
    assert before is not None and before.newest == older

    assert mine.post("/notifications/read", json={"ids": [newer]}).json() == {
        "updated": 1
    }
    mark_read(store, sender, [], {older}, before)
    assert store.held_file_read(sender) == (START + timedelta(minutes=later), newer)
    assert mine.get("/notifications").json() == {
        "items": [held_notice(newer, 2, False)],
        "unread_count": 0,
    }


def test_no_notice_while_whatsapp_receiving_is_off(pool, people, bell):
    sender, _ = people
    waiting = hold(pool, sender, 0)
    bell.whatsapp["on"] = False
    client = bell.as_person(sender)
    assert client.get("/notifications").json() == {"items": [], "unread_count": 0}
    assert client.post("/notifications/read", json={"ids": [waiting]}).json() == {
        "updated": 0
    }
    bell.whatsapp["on"] = True
    assert client.get("/notifications").json()["items"] == [held_notice(waiting, 1, True)]


def test_no_notice_while_the_bell_is_off(pool, people, bell, monkeypatch):
    sender, _ = people
    hold(pool, sender, 0)
    monkeypatch.setenv("CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED", "false")
    assert bell.as_person(sender).get("/notifications").status_code == 404


@contextmanager
def rows_received():
    """How many rows the database sends back for each statement of the block."""

    received: list[int] = []
    execute = psycopg.Cursor.execute

    def counted(cursor, *args, **kwargs):
        done = execute(cursor, *args, **kwargs)
        if cursor.description is not None:
            received.append(cursor.rowcount)
        return done

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Cursor, "execute", counted)
        yield received


def test_the_bell_fetches_the_same_rows_however_many_files_have_left(pool, people, bell):
    sender, _ = people
    waiting = [hold(pool, sender, minutes) for minutes in (0, 2, 4)]
    mine = bell.as_person(sender)

    def read() -> tuple[dict, int]:
        with rows_received() as received:
            body = mine.get("/notifications").json()
        return body, sum(received)

    before = read()
    assert before[0]["items"] == [held_notice(waiting[2], 3, True)]
    # Sixty files that each left as the next one arrived, an hour before.
    for minutes in range(-120, -60):
        assign(pool, hold(pool, sender, minutes), minutes + 1)
    assert read() == before


@pytest.mark.parametrize("seed", range(8))
def test_the_bell_reads_the_run_the_whole_history_gives(pool, people, seed):
    from argus.domain.business.notifications.held import open_run, waiting_run
    from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles

    sender, other = people
    files_of = PostgresHeldFiles(PostgresDocumentStore(pool, InMemorySourceObjects()))
    chance = random.Random(seed)
    waiting: list[str] = []
    minutes = 0
    hold(pool, other, 0)
    for _ in range(36):
        # Zero keeps files at one instant, and a file held as another leaves.
        minutes += chance.choice((0, 0, 1, 2, 7))
        if waiting and chance.random() < 0.55:
            leaves = waiting.pop(chance.randrange(len(waiting)))
            chance.choice((assign, expire))(pool, leaves, minutes)
        else:
            waiting.append(hold(pool, sender, minutes))
        assert open_run(files_of, sender) == waiting_run(
            files_of.list_for_user(sender)
        )


@pytest.fixture
def ajustes(pool, monkeypatch):
    """Ajustes' WhatsApp status route over the same rows, with WhatsApp on."""

    from argus.api import whatsapp
    from argus.api.routers import whatsapp as routes
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    documents = SimpleNamespace(
        store=PostgresDocumentStore(pool, InMemorySourceObjects())
    )
    monkeypatch.setattr(routes, "documents_service", lambda: documents)
    monkeypatch.setattr(whatsapp, "whatsapp_receiving_available", lambda *_: True)
    monkeypatch.setattr(routes, "sender_businesses_with_tax_ids", lambda _: ())
    person = {"id": ""}
    app = FastAPI()
    app.include_router(routes.link_router)
    app.dependency_overrides[whatsapp.require_whatsapp_sender] = lambda: (
        whatsapp.WhatsAppSenderContext(SimpleNamespace(), person["id"], None)
    )
    with TestClient(app) as client:

        def held_count(person_id: str) -> int:
            person["id"] = person_id
            response = client.get("/whatsapp/link")
            assert response.status_code == 200
            return response.json()["held_count"]

        yield held_count


def test_the_bell_and_ajustes_show_one_waiting_count(pool, people, bell, ajustes):
    from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles

    files_of = PostgresHeldFiles(PostgresDocumentStore(pool, InMemorySourceObjects()))
    sender, other = people

    def shown(person_id: str) -> tuple[int, int, int]:
        items = bell.as_person(person_id).get("/notifications").json()["items"]
        bell_count = next(
            (i["count"] for i in items if i["kind"] == "whatsapp_files_waiting"), 0
        )
        owner = files_of.waiting_count(person_id)
        return bell_count, ajustes(person_id), owner

    earlier = hold(pool, sender, -60)
    assign(pool, earlier, -50)
    hold(pool, other, 0)
    files = [hold(pool, sender, minutes) for minutes in (0, 2, 4)]
    assert shown(sender) == (3, 3, 3)
    files.append(hold(pool, sender, 6))
    assert shown(sender) == (4, 4, 4)
    assign(pool, files[0], 7)
    expire(pool, files[1], 8)
    assert shown(sender) == (2, 2, 2)
    assign(pool, files[2], 9)
    assign(pool, files[3], 10)
    assert shown(sender) == (0, 0, 0)
    assert shown(other) == (1, 1, 1)


@contextmanager
def acting_as(db, role, user_id):
    with db.transaction(force_rollback=True):
        db.execute("set local role " + role)
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            ('{"sub":"' + user_id + '"}',),
        )
        yield


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_clients_cannot_read_or_write_held_notice_reads(pool, people, role):
    from argus.domain.business.notifications.store import PostgresNotificationStore

    sender, _ = people
    run = hold(pool, sender, 0)
    PostgresNotificationStore(pool).read_held_file(sender, run, START)
    with pool.connection() as db:
        assert db.execute(
            "select relrowsecurity from pg_class"
            " where oid='public.whatsapp_held_notice_reads'::regclass"
        ).fetchone() == (True,)
        for statement in (
            "select * from public.whatsapp_held_notice_reads",
            "update public.whatsapp_held_notice_reads set run_id=user_id",
            f"insert into public.whatsapp_held_notice_reads(user_id,run_id,run_held_at)"
            f" values('{sender}','{run}','{START.isoformat()}')",
        ):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                acting_as(db, role, sender),
            ):
                db.execute(statement)


def test_a_reading_belongs_to_its_person_and_goes_with_their_account(pool, people):
    from argus.domain.business.notifications.store import PostgresNotificationStore

    sender, other = people
    first, later = hold(pool, sender, 0), hold(pool, sender, 5)
    store = PostgresNotificationStore(pool)
    assert store.held_file_read(sender) is None
    store.read_held_file(sender, first, START)
    store.read_held_file(sender, later, START + timedelta(minutes=5))
    assert store.held_file_read(sender) == (START + timedelta(minutes=5), later)
    assert store.held_file_read(other) is None
    with pool.connection() as db, db.transaction(force_rollback=True):
        db.execute("delete from auth.users where id=%s", (sender,))
        assert db.execute(
            "select count(*) from public.whatsapp_held_notice_reads where user_id=%s",
            (sender,),
        ).fetchone() == (0,)


def test_a_request_cannot_move_the_mark_to_an_unlisted_file(pool, people, bell):
    from argus.domain.business.notifications.store import PostgresNotificationStore

    sender, _ = people
    store = PostgresNotificationStore(pool)
    mine = bell.as_person(sender)
    waiting = hold(pool, sender, -5)
    assert mine.post("/notifications/read", json={"ids": [fake.uuid4()]}).json() == {
        "updated": 0,
    }
    assert store.held_file_read(sender) is None
    assert mine.post("/notifications/read", json={"ids": [waiting]}).json() == {
        "updated": 1,
    }
    assert store.held_file_read(sender) == (START - timedelta(minutes=5), waiting)
