"""What the database sends for the Business screens, the owner's main actions
and the worker's jobs, on a synthetic Business at each size of ``SEEDS``. Each
walk prints a table, and each call is held to a limit on the bytes it is sent."""

from __future__ import annotations

import asyncio
import faulthandler
import json
import os
import signal
import sys
import threading
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple
from uuid import uuid4

import httpx
import psycopg
import pytest
import yaml
from argus.api import whatsapp as whatsapp_api
from argus.api.business_schemas import CONSENT_VERSIONS
from argus.api.documents import documents_service
from argus.domain.business.receipts import CLOSED
from argus.domain.connection_budget import budget_for
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.ingestion.documents import objects
from argus.domain.ingestion.documents.jobs import run_attempt
from psycopg_pool import ConnectionPool

from tests import business_production_switches as switches
from tests import read_size_support as support
from tests import test_business_receipt_uploader_routes_postgres as uploader
from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business.receipt_stub import receipt_details
from tests.business_accept_support import accepting
from tests.business_list_mix import SCALING_KINDS, _dossier, _read, seed, stubbed
from tests.business_list_old_path import whole_receipts
from tests.business_statement_scaling import PURCHASES, SCREEN_READS
from tests.document_reads_support import leave_reads_waiting, take
from tests.ingestion import whatsapp_support as wa
from tests.ingestion.test_whatsapp_idle_statements import Clock
from tests.read_size_support import MeteredDatabase, Read, Row, growth, shape, table
from tests.tax_id_support import business_rnc
from tests.test_business_request_statements_postgres import (
    access_lines,
    counted,
    first_of_each_kind,
    written,
)
from tests.test_business_scope_switch_routes_postgres import API
from tests.test_document_worker_postgres import clear_waiting_queue
from workflows import document_job, document_worker
from workflows.document_job import postgres_documents_service

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig
phone = uploader.phone
meter = support.meter
production_env = switches.production_env
production_rig = switches.production_rig

class Seed(NamedTuple):
    """The receipts seeded before a walk."""

    #: Every kind of ``PRINTED`` in turn.
    mixed: int
    #: Accepted purchases only, seeded after those.
    accepted: int = 0


SEEDS = {"20": Seed(20), "100": Seed(100), "20 and 30 accepted": Seed(20, 30)}
SMALLEST = "20"
#: Lines each synthetic receipt prints beyond the fixture's.
LINES = 6
PRODUCTS = (
    "Cemento gris 42.5 kg",
    "Varilla corrugada 3/8",
    "Tubo PVC 1/2 x 19 pies",
    "Pintura acrilica 1 gal",
    "Tornillo drywall 6 x 1",
    "Alambre dulce calibre 18",
)
#: Each table that holds a part of a receipt, with the column that names its owner.
RECEIPT_TABLES = {
    "financial_source_connections": "user_id",
    "financial_document_extractions": "user_id",
    "financial_import_events": "user_id",
    "financial_import_observations": "user_id",
    "business_draft_revisions": "space_id",
}
NAMED_SHARE = 0.05
#: The index of the first receipt uploaded after the seed.
FRESH = 201
WARM_UP_SECONDS = 300
STUCK_AFTER_SECONDS = 900
REPLIES_OFF = "replies off"
PULL_NOT_COUNTED = "without the pull that takes it"
READS = (
    *(read for read in SCREEN_READS if "/business/email" not in read[2]),
    ("GET /business/activity", "GET", "/business/activity", {}),
    ("GET /business/search", "GET", "/business/search", {"params": {"q": "FERRETERIA"}}),
    (
        "GET /business/search/matches",
        "GET",
        "/business/search/matches",
        {"params": {"q": "FERRETERIA", "list": "bandeja"}},
    ),
    ("GET /business/search/recents", "GET", "/business/search/recents", {}),
    (
        "GET /business/consent",
        "GET",
        "/business/consent",
        {"params": {"version": CONSENT_VERSIONS[-1]}},
    ),
    ("GET /business/access", "GET", "/business/access", {}),
    ("GET /business/report-views", "GET", "/business/report-views", {}),
    ("GET /business/fiscal-profile", "GET", "/business/fiscal-profile", {}),
    ("GET /business/fiscal-profile/fields", "GET", "/business/fiscal-profile/fields", {}),
    ("GET /me", "GET", "/me", {}),
)
KB = 1024
#: What every request reads before its own work: identity, grant, space and version.
REQUEST_BYTES = 4 * KB
#: One receipt in full with its history.
ONE_RECEIPT_BYTES = 64 * KB
#: The three JSON values a listed row is built from, each read once.
LISTED_ROW_BYTES = 8 * KB
#: The class and mark of a receipt whose body is not read.
HEAD_ROW_BYTES = 512
#: A call about one receipt, or about none, reads no row for each receipt.
NO_ROW_BYTES = 16
IDLE_VALUE_BYTES = 0
#: One poller's pulls in an hour. A second poller is over it.
IDLE_WIRE_BYTES_AN_HOUR = 256 * KB


class Held(NamedTuple):
    """The receipts a Business holds: in the Bandeja, and closed."""

    open: int
    closed: int


class Limit(NamedTuple):
    """The wire bytes a call may be sent: ``fixed``, and a number for each
    open and each closed receipt the Business holds."""

    fixed: int
    each_open: int = NO_ROW_BYTES
    each_closed: int = NO_ROW_BYTES

    def of(self, held: Held) -> int:
        return self.fixed + self.each_open * held.open + self.each_closed * held.closed


SHELL = Limit(4 * REQUEST_BYTES)
ONE_RECEIPT = Limit(ONE_RECEIPT_BYTES)
INBOX = Limit(REQUEST_BYTES, LISTED_ROW_BYTES, HEAD_ROW_BYTES)
#: A record is a closed receipt.
RECORDS = Limit(REQUEST_BYTES, 0, LISTED_ROW_BYTES)
#: Each call's limit by its name in the walk; any other call is held to ``SHELL``.
LIMITS = {
    name: limit
    for limit, names in (
        (
            INBOX,
            (
                "GET /business/overview",
                "GET /business/receipts inbox",
                "GET /business/receipts inbox, one receipt changed",
                "GET /business/receipt-activity",
            ),
        ),
        (
            Limit(REQUEST_BYTES, LISTED_ROW_BYTES, LISTED_ROW_BYTES),
            ("GET /business/receipts all",),
        ),
        (
            Limit(REQUEST_BYTES, LISTED_ROW_BYTES, HEAD_ROW_BYTES + LISTED_ROW_BYTES),
            ("GET /business/month-close",),
        ),
        (
            RECORDS,
            (
                "POST /business/reports/query",
                "POST /business/reports/export/preview",
                "POST /business/reports/export",
            ),
        ),
        (
            Limit(INBOX.fixed + ONE_RECEIPT_BYTES, INBOX.each_open, INBOX.each_closed),
            tuple(
                f"POST /business/drafts/{{id}}/{action}"
                for action in ("approve", "delete", "restore")
            ),
        ),
        (
            Limit(REQUEST_BYTES, 0, 0),
            (
                "GET /business/receipts inbox, nothing changed",
                "POST /webhooks/whatsapp, link code",
                "POST /webhooks/whatsapp, one photo",
            ),
        ),
        (
            Limit(ONE_RECEIPT_BYTES, 0, 0),
            ("POST /business/receipts", "worker: WhatsApp download pass, one photo"),
        ),
        (
            Limit(2 * ONE_RECEIPT_BYTES),
            (
                "worker: one uploaded receipt read and built",
                "worker: one WhatsApp photo read and landed",
            ),
        ),
        (
            ONE_RECEIPT,
            (
                "GET /business/activity",
                "GET /business/search",
                "GET /business/search/matches",
                "GET /business/search/recents",
                "POST /business/receipts/{id}/read",
                "PATCH /business/drafts/{id}/review",
                *(
                    f"GET /business/{read} [{kind}]"
                    for read in ("receipts/{id}", "drafts/{id}/dossier", "receipts/{id}/preview")
                    for kind in ("purchase", "accepted")
                ),
            ),
        ),
    )
    for name in names
}
#: The reads that take a closed receipt by its head alone. The export preview
#: does too: it names its files to the minute, so two of its answers may differ.
BY_HEAD = (
    "GET /business/receipts inbox",
    "GET /business/receipt-activity",
    "GET /business/month-close",
)
#: The seed whose bytes ``OVER_LIMIT`` records.
RECORDED_AT = "100"
#: The calls over their limit, each with the wire bytes it is sent at
#: ``RECORDED_AT`` receipts.
OVER_LIMIT = {
    # The accepted-heavy seed reads money rows and closed arrivals as well as open reviews.
    "GET /business/overview": 348_294,
    # Search reads the shown receipts' review standings and approved 606 facts.
    "GET /business/search": 122_219,
    # The write and its complete dossier plus the open-receipt counts exceed the small seed.
    "POST /business/drafts/{id}/approve": 435_820,
    # A first RNC rechecks the identity of every open draft.
    "PATCH /business/fiscal-profile, first RNC": 21_074,
}
#: How far over its recorded bytes a named call may be sent. Two runs of one
#: tree differ by less.
SLACK = 0.005


def printed(index: int) -> list[dict[str, Any]]:
    """The fixture's lines and ``LINES`` more of this receipt's own."""

    lines = []
    for line in range(LINES):
        quantity, price = 1 + line % 4, Decimal(f"{90 + line}.50")
        lines.append(
            {
                "id": f"linea-{line}",
                "description": f"{PRODUCTS[(index + line) % len(PRODUCTS)]}, lote {index}-{line}",
                "quantity": str(quantity),
                "unit_price": str(price),
                "total": str(quantity * price),
            }
        )
    return [*receipt_details()["items"], *lines]


def _printed(kind: tuple) -> tuple:
    name, read, actions = kind
    return name, lambda i, d: {**read(i, d), "items": printed(i)}, actions


PRINTED = tuple(_printed(kind) for kind in SCALING_KINDS)


def production_worker_settings() -> dict[str, str]:
    blueprint = yaml.safe_load((Path(__file__).parents[1] / "render.yaml").read_text())
    [worker] = [
        service
        for service in blueprint["services"]
        if service["name"] == "cuadrao-documents-worker"
    ]
    return {
        entry["key"]: str(entry["value"])
        for entry in worker["envVars"]
        if entry["key"].startswith("CUADRAO_DOCUMENT_JOBS_") and "value" in entry
    }


@pytest.fixture(autouse=True)
def stopped_when_stuck(capsys: pytest.CaptureFixture[str]) -> Iterator[None]:
    """A test that hangs ends the run with every thread's stack. The job has
    no time limit of its own."""

    def stop() -> None:
        with capsys.disabled():
            faulthandler.dump_traceback(all_threads=True)
            os._exit(1)

    watch = threading.Timer(STUCK_AFTER_SECONDS, stop)
    watch.daemon = True
    watch.start()
    try:
        yield
    finally:
        watch.cancel()


@pytest.fixture
def web(people):
    """The phone sends to the Business the rig seeded."""

    return people


@pytest.fixture(scope="module")
def measured() -> dict[str, Walk]:
    """Each seed's walk, kept so a later one shows the growth and the last
    test holds every call to its limit."""

    return {}


def show(capsys: pytest.CaptureFixture[str], title: str, lines: list[str]) -> None:
    with capsys.disabled():
        sys.stdout.write("".join(f"\nread-size | {line}" for line in (title, *lines)) + "\n")


def _owned(rig) -> dict[str, tuple[str, str]]:
    """Each receipt table with its owner column and this Business's value of it."""

    owners = {"user_id": rig.alice.id, "space_id": rig.alice.space_id}
    return {name: (column, owners[column]) for name, column in RECEIPT_TABLES.items()}


def sized(rig) -> str:
    with psycopg.connect(shared.DSN) as db:
        found = [
            (
                name,
                *db.execute(
                    "select count(*), coalesce(avg(octet_length(t::text)), 0)::int"
                    f" from public.{name} t where {column} = %s",
                    (owner,),
                ).fetchone(),
            )
            for name, (column, owner) in _owned(rig).items()
        ]
    return ", ".join(f"{name} {rows} rows of {size} B" for name, rows, size in found)


def held(rig) -> Held:
    listed = {
        view: len(
            rig.client.get(
                f"{API}/business/receipts", params={"view": view}, headers=rig.alice.headers
            ).json()["items"]
        )
        for view in ("inbox", "all")
    }
    return Held(listed["inbox"], listed["all"] - listed["inbox"])


def _weight(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def json_columns(rig) -> list[str]:
    """Each JSON column of the receipt tables: its average bytes where it is
    set, and the keys that hold the most of it, two levels deep."""

    lines = []
    with psycopg.connect(shared.DSN) as db:
        for name, (owner_column, owner) in _owned(rig).items():
            columns = db.execute(
                "select column_name from information_schema.columns"
                " where table_schema = 'public' and table_name = %s and data_type = 'jsonb'"
                " order by ordinal_position",
                (name,),
            ).fetchall()
            for (column,) in columns:
                held = db.execute(
                    f"select {column} from public.{name}"
                    f" where {owner_column} = %s and {column} is not null",
                    (owner,),
                ).fetchall()
                if not held:
                    continue
                keys: dict[str, int] = {}
                for (value,) in held:
                    for key, part in value.items() if isinstance(value, dict) else ():
                        keys[key] = keys.get(key, 0) + _weight(part)
                        for inner, piece in part.items() if isinstance(part, dict) else ():
                            path = f"{key}.{inner}"
                            keys[path] = keys.get(path, 0) + _weight(piece)
                total = sum(_weight(value) for (value,) in held)
                named = ", ".join(
                    f"{key} {size // len(held)}"
                    for key, size in sorted(keys.items(), key=lambda item: -item[1])
                    if size >= NAMED_SHARE * total
                )
                lines.append(
                    f"{name}.{column}: {len(held)} rows of {total // len(held)} B. {named}"
                )
    return lines


class Walk:
    def __init__(self, rig, hop: MeteredDatabase) -> None:
        self.rig, self.meter = rig, hop
        self.rows: list[Row] = []
        #: What the Business held when each row was counted, row by row.
        self.held: list[Held] = []
        self.failures: list[str] = []
        #: The closed receipts as the whole list last showed them, by id.
        self.closed: dict[str, dict] | None = None

    def counted(self) -> None:
        """Each row measured since the last count is held to what the
        Business holds now."""

        now = held(self.rig)
        self.held += [now] * (len(self.rows) - len(self.held))

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """A failure here is kept for the end, so the rest is still measured."""

        try:
            yield
        except Exception:
            self.failures.append(f"{name}: {traceback.format_exc(limit=-6)}")

    def _send(self, method: str, path: str, kwargs: dict) -> tuple[Read, httpx.Response, int]:
        kwargs = {"headers": self.rig.alice.headers, **kwargs}
        with access_lines() as lines, self.meter.window() as read:
            answer = self.rig.client.request(method, f"{API}{path}", **kwargs)
        return read, answer, sum(counted(line)[0] for line in lines)

    def call(
        self,
        name: str,
        method: str,
        path: str,
        *,
        expect: int = 200,
        again: bool = False,
        **kwargs: Any,
    ) -> httpx.Response:
        """One request. With ``again`` it is sent twice and the second kept; a
        first that was sent other counts is noted."""

        first = self._send(method, path, kwargs)[0] if again else None
        read, answer, app = self._send(method, path, kwargs)
        note = ""
        if first is not None and first.counts != read.counts:
            note = f"first call: {first.statements} stmts, {first.value_bytes} B"
        self.rows.append(Row(name, read, len(answer.content), app, note))
        if answer.status_code != expect:
            self.failures.append(f"{name}: {answer.status_code} {answer.text[:300]}")
        if app > read.statements:
            self.failures.append(f"{name}: the app sent {app}, the hop saw {read.statements}")
        if method != "GET":
            self.agreed(name, receipt=path.startswith(("/business/drafts/", "/business/receipts")))
        return answer

    def agreed(self, after: str, *, receipt: bool = True) -> None:
        """After a write, each read of ``BY_HEAD`` answers as when every
        receipt is read whole. After a write to a ``receipt``, no receipt that
        was closed before it and is closed after it has changed."""

        client, owner = self.rig.client, self.rig.alice.headers

        def answers() -> dict[str, Any]:
            return {
                name: client.request(method, f"{API}{path}", headers=owner, **kwargs).json()
                for name, method, path, kwargs in READS
                if name in BY_HEAD
            }

        from_heads = answers()
        with whole_receipts():
            whole = answers()
        self.failures += [
            f"after {after}: {name} by heads differs from whole receipts"
            for name in BY_HEAD
            if from_heads[name] != whole[name]
        ]
        listed = client.get(f"{API}/business/receipts", params={"view": "all"}, headers=owner)
        closed = {row["id"]: row for row in listed.json()["items"] if row["status"] in CLOSED}
        before = self.closed if receipt and self.closed is not None else closed
        changed = sorted(key for key in closed.keys() & before.keys() if closed[key] != before[key])
        if changed:
            self.failures.append(f"after {after}: closed receipts changed: {changed}")
        self.closed = closed

    @contextmanager
    def work(self, name: str, note: str = "") -> Iterator[None]:
        with self.meter.window() as read:
            try:
                yield
            finally:
                self.rows.append(Row(name, read, note=note))


def screens(walk: Walk, by_kind: dict[str, list[str]]) -> None:
    owner = walk.rig.alice.headers
    for name, method, path, kwargs in READS:
        with walk.step(name):
            walk.call(name, method, path, again=True, **kwargs)
    with walk.step("the Business profile"):
        profile = f"/business/spaces/{walk.rig.alice.space_id}/profile"
        walk.call("GET /business/spaces/{id}/profile", "GET", profile, again=True)
    with walk.step("the list when nothing changed"):
        listed = walk.rig.client.get(
            f"{API}/business/receipts", params={"view": "inbox"}, headers=owner
        )
        walk.call(
            "GET /business/receipts inbox, nothing changed",
            "GET",
            "/business/receipts",
            expect=304,
            again=True,
            params={"view": "inbox"},
            headers={**owner, "If-None-Match": listed.headers["etag"]},
        )
    for kind in ("purchase", "accepted"):
        with walk.step(f"an open receipt [{kind}]"):
            receipt = by_kind[kind][0]
            detail = walk.call(
                f"GET /business/receipts/{{id}} [{kind}]",
                "GET",
                f"/business/receipts/{receipt}",
                again=True,
            )
            walk.call(
                f"GET /business/drafts/{{id}}/dossier [{kind}]",
                "GET",
                f"/business/drafts/{detail.json()['draft_id']}/dossier",
                again=True,
            )
            walk.call(
                f"GET /business/receipts/{{id}}/preview [{kind}]",
                "GET",
                f"/business/receipts/{receipt}/preview",
                again=True,
            )


def changes(walk: Walk) -> None:
    rig, owner = walk.rig, walk.rig.alice.headers
    fresh = iter(range(FRESH, FRESH + 50))

    def uploaded() -> tuple[str, dict]:
        receipt = _read(rig, rig.alice, next(fresh), lambda i, d: {"items": printed(i)})
        return receipt, _dossier(rig, rig.alice, receipt)

    with walk.step("mark seen"):
        receipt, _ = uploaded()
        detail = rig.client.get(f"{API}/business/receipts/{receipt}", headers=owner).json()
        walk.call(
            "POST /business/receipts/{id}/read",
            "POST",
            f"/business/receipts/{receipt}/read",
            json={"completion_cursor": detail["activity"]["completion_cursor"] or "0" * 64},
        )
    with walk.step("edit, then the list"):
        _, dossier = uploaded()
        listed = rig.client.get(
            f"{API}/business/receipts", params={"view": "inbox"}, headers=owner
        )
        walk.call(
            "PATCH /business/drafts/{id}/review",
            "PATCH",
            f"/business/drafts/{dossier['draft_id']}/review",
            json={
                "version": dossier["version"],
                "facts": {"counterparty": {"state": "known", "value": "FERRETERIA REVISADA"}},
            },
            headers=written(rig),
        )
        walk.call(
            "GET /business/receipts inbox, one receipt changed",
            "GET",
            "/business/receipts",
            again=True,
            params={"view": "inbox"},
            headers={**owner, "If-None-Match": listed.headers["etag"]},
        )
    with walk.step("accept"):
        _, dossier = uploaded()
        walk.call(
            "POST /business/drafts/{id}/approve",
            "POST",
            f"/business/drafts/{dossier['draft_id']}/approve",
            json=accepting(dossier, dossier["approval_action"]),
            headers=written(rig),
        )
    with walk.step("delete and restore"):
        _, dossier = uploaded()
        for action in ("delete", "restore"):
            walk.call(
                f"POST /business/drafts/{{id}}/{action}",
                "POST",
                f"/business/drafts/{dossier['draft_id']}/{action}",
                headers=written(rig),
            )
    with walk.step("export"):
        walk.call(
            "POST /business/reports/export",
            "POST",
            "/business/reports/export",
            json={"report": PURCHASES, "mode": "dgii", "format": "csv"},
        )


def upload_and_read(walk: Walk) -> None:
    """One upload as the API serves it, then its read on a pool of its own,
    as the worker holds one."""

    rig = walk.rig
    with pytest.MonkeyPatch.context() as patch:
        leave_reads_waiting(patch)
        answer = walk.call(
            "POST /business/receipts",
            "POST",
            "/business/receipts",
            content=stubbed(rig, FRESH + 50, lambda i, d: {"items": printed(i)}),
            headers={
                **rig.alice.headers,
                "Content-Type": "image/png",
                "Idempotency-Key": str(uuid4()),
                "X-Document-Filename": "recibo.png",
            },
        )
    receipt = answer.json()["id"]
    reads = int(production_worker_settings()["CUADRAO_DOCUMENT_JOBS_MAX_READS"])
    with TimedConnectionPool(shared.DSN, budget_for(shared.DSN).worker(reads)) as own:
        own.wait()
        worker = postgres_documents_service(own, rig.documents.store.objects, rig.stub)
        attempt = take(worker, rig.alice.id, receipt)
        assert attempt is not None, "the upload left no read waiting"
        with walk.work("worker: one uploaded receipt read and built", PULL_NOT_COUNTED):
            outcome = asyncio.run(run_attempt(worker, receipt, attempt))
    assert outcome == "prepared", outcome
    walk.agreed("worker: one uploaded receipt read and built")


def whatsapp_arrival(walk: Walk, request: pytest.FixtureRequest) -> None:
    """The Business gets its RNC, then a linked person sends one photo, which
    is saved, read and landed. The phone fixture turns replies off."""

    rig, owner = walk.rig, walk.rig.alice.headers
    send = request.getfixturevalue("phone")
    profile = rig.client.get(f"{API}/business/fiscal-profile", headers=owner).json()
    walk.call(
        "PATCH /business/fiscal-profile, first RNC",
        "PATCH",
        "/business/fiscal-profile",
        json={
            "name": profile["name"],
            "previous_name": profile["name"],
            "tax_id": {"type": "rnc", "value": business_rnc()},
            "previous_tax_id": None,
        },
        headers=written(rig),
    )
    intake = whatsapp_api.whatsapp_runtime().intake
    post, download = uploader._post_phone_message, intake.download_due
    names = iter(("POST /webhooks/whatsapp, link code", "POST /webhooks/whatsapp, one photo"))

    def posted(world: Any, payload: dict) -> None:
        with access_lines() as lines, walk.meter.window() as read:
            post(world, payload)
        name = next(names, "POST /webhooks/whatsapp, one more message")
        logged = sum(counted(line)[0] for line in lines)
        walk.rows.append(Row(name, read, logged_statements=logged, note=REPLIES_OFF))

    async def downloaded(**kwargs: Any) -> int:
        with walk.work("worker: WhatsApp download pass, one photo", REPLIES_OFF):
            return await download(**kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(uploader, "_post_phone_message", posted)
        patch.setattr(intake, "download_due", downloaded)
        source = send(wa.ALICE_PHONE, wa.RECEIPT_PNG + b"\x17")
    service = documents_service()
    attempt = take(service, rig.alice.id, source)
    assert attempt is not None, "the photo left no read waiting"
    note = f"{REPLIES_OFF}, on the API's document service, {PULL_NOT_COUNTED}"
    with walk.work("worker: one WhatsApp photo read and landed", note):
        outcome = asyncio.run(run_attempt(service, source, attempt))
    assert outcome == "prepared", outcome
    walk.agreed("worker: one WhatsApp photo read and landed")


def test_the_meter_counts_what_the_database_sends(meter: MeteredDatabase) -> None:
    with psycopg.connect(shared.DSN, autocommit=True) as db:
        wide = "select repeat('x', 1000) as wide, null::text as empty from generate_series(1, 3)"
        with meter.window() as read:
            db.execute(wide)
        assert (read.counts, read.connections_opened) == ((1, 3, 3000), 0)
        assert read.by_statement[shape(wide)].value_bytes_by_column == {"wide": 3000}
        # A row is its type, its length, a count of two values, their two
        # lengths and the one value that is not null.
        assert 3 * 1015 < read.wire_bytes < 3 * 1015 + 400
        with meter.window() as read, db.pipeline():
            db.execute("select 'ab'")
            db.execute("select %s::text from generate_series(1, 2)", ("cde",))
        assert read.counts == (2, 3, 8)
        with meter.window() as read:
            for _ in range(2):
                db.execute("select %s::int + 1", (1,), prepare=True)
        assert read.by_statement[shape("select %s::int + 1")].counts == (2, 2, 2)
    assert meter.parse_error is None, meter.parse_error
    assert not meter.bypassed_at, meter.bypassed_at


@pytest.mark.parametrize("seeded", SEEDS)
def test_what_each_screen_action_and_job_is_sent(
    meter: MeteredDatabase,
    production_rig,
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
    measured: dict[str, Walk],
    seeded: str,
) -> None:
    seeds, smallest = SEEDS[seeded], SEEDS[SMALLEST]
    walk, sizes = Walk(production_rig, meter), "the seed failed"
    try:
        kinds = seed(walk.rig, walk.rig.alice, seeds.mixed, workers=3, kinds=PRINTED)
        seed(
            walk.rig,
            walk.rig.alice,
            seeds.accepted,
            first=seeds.mixed + 1,
            workers=3,
            kinds=PRINTED[1:2],
        )
        sizes = sized(walk.rig)
        with walk.step("screens"):
            screens(walk, first_of_each_kind(kinds))
            walk.counted()
        with walk.step("changes"):
            changes(walk)
            walk.counted()
        with walk.step("upload and read"):
            upload_and_read(walk)
        with walk.step("WhatsApp arrival"):
            whatsapp_arrival(walk, request)
    finally:
        with walk.step("the last count"):
            walk.counted()
        measured[seeded] = walk
        first = walk.held[0] if walk.held else Held(0, 0)
        show(
            capsys,
            f"{seeded} receipts, each printing {len(printed(0))} lines;"
            f" {first.open} open of {sum(first)} listed; {sizes}",
            table(walk.rows, meter.first_sites),
        )
        if seeded != SMALLEST and SMALLEST in measured:
            show(
                capsys,
                f"from {SMALLEST} to {seeded} receipts",
                growth(measured[SMALLEST].rows, walk.rows, sum(seeds) - sum(smallest)),
            )
        if seeded == RECORDED_AT:
            show(capsys, "the JSON columns of a receipt", json_columns(walk.rig))
    assert meter.parse_error is None, meter.parse_error
    assert not meter.bypassed_at, meter.bypassed_at
    assert not walk.failures, walk.failures


def test_each_call_is_sent_no_more_than_its_limit(measured: dict[str, Walk]) -> None:
    assert measured.keys() == SEEDS.keys(), f"only these walks ran: {sorted(measured)}"
    over = {
        row.name
        for walk in measured.values()
        for row, holds in zip(walk.rows, walk.held, strict=True)
        if row.read.wire_bytes > LIMITS.get(row.name, SHELL).of(holds)
    }
    sent = {row.name: row.read.wire_bytes for row in measured[RECORDED_AT].rows}
    problems = [
        *(
            f"{name} is over its limit: bring it within, or name it in OVER_LIMIT"
            for name in sorted(over - OVER_LIMIT.keys())
        ),
        *(
            f"{name} is within its limit: take it out of OVER_LIMIT"
            for name in sorted(OVER_LIMIT.keys() - over)
        ),
        *(
            f"{name} is sent {sent[name]} B at {RECORDED_AT} receipts,"
            f" more than the {recorded} B recorded for it"
            for name, recorded in OVER_LIMIT.items()
            if sent.get(name, 0) > recorded * (1 + SLACK)
        ),
    ]
    assert not problems, problems


@pytest.mark.asyncio
async def test_what_an_idle_worker_is_sent_in_an_hour(
    meter: MeteredDatabase,
    production_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked: list[str] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        raise AssertionError("the idle worker reached outside the database")

    for name, value in production_worker_settings().items():
        monkeypatch.setenv(name, value)
    # Only the API holds the webhook credentials.
    monkeypatch.setenv("CUADRAO_WHATSAPP_VERIFY_TOKEN", "")
    monkeypatch.setenv("CUADRAO_WHATSAPP_APP_SECRET", "")
    with ConnectionPool(shared.DSN, min_size=0, max_size=1) as own:
        clear_waiting_queue(own)
    clock = Clock(monkeypatch)
    handlers: dict[int, Callable[[], None]] = {}
    monkeypatch.setattr(clock.loop, "add_signal_handler", handlers.__setitem__)
    monkeypatch.setattr(document_worker, "require_database_url", lambda: shared.DSN)
    monkeypatch.setattr(document_worker, "document_listener_url", lambda _: None)
    monkeypatch.setattr(
        document_worker, "storage_source_objects", objects.InMemorySourceObjects
    )
    monkeypatch.setattr(
        document_worker,
        "postgres_documents_service",
        lambda pool, store: postgres_documents_service(pool, store, wa.RefusingExtractor()),
    )
    monkeypatch.setattr(
        document_worker,
        "httpx",
        SimpleNamespace(
            AsyncClient=lambda: httpx.AsyncClient(transport=httpx.MockTransport(refuse))
        ),
    )
    monkeypatch.setattr(document_job, "_clock", clock.now)
    rows: list[Row] = []
    worker = asyncio.create_task(document_worker.serve())
    try:
        for name, until in (
            (f"worker idle: its first {WARM_UP_SECONDS} seconds", WARM_UP_SECONDS),
            ("worker idle: one hour after them", WARM_UP_SECONDS + 3600),
        ):
            with meter.window() as read:
                await clock.advance_to(until)
            rows.append(Row(name, read))
    finally:
        settings = production_worker_settings()
        show(capsys, f"idle worker, settings {settings}", table(rows, meter.first_sites))
        handlers[signal.SIGTERM]()
        await worker
    assert meter.parse_error is None, meter.parse_error
    assert not meter.bypassed_at, meter.bypassed_at
    assert not asked, asked
    hour = rows[-1].read
    assert hour.statements and not hour.files
    assert hour.value_bytes <= IDLE_VALUE_BYTES, hour.value_bytes
    assert hour.wire_bytes <= IDLE_WIRE_BYTES_AN_HOUR, hour.wire_bytes
