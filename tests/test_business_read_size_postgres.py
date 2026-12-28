"""Over HTTP, on the real app, Auth and Postgres, under production's switches:
what the database sends for each Business screen, each action and each worker
job, on a synthetic Business at two sizes. A hop in front of Postgres counts
it (``read_size_support``) and each run prints its table."""

from __future__ import annotations

import asyncio
import faulthandler
import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
import yaml
from argus.api import whatsapp as whatsapp_api
from argus.api.business_schemas import CONSENT_VERSIONS
from argus.api.documents import documents_service
from argus.domain.connection_budget import budget_for
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.ingestion.documents import objects
from argus.domain.ingestion.documents.jobs import run_attempt
from psycopg_pool import ConnectionPool

from tests import test_business_receipt_uploader_routes_postgres as uploader
from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business.receipt_stub import receipt_details
from tests.business_accept_support import accepting
from tests.business_list_mix import SCALING_KINDS, _dossier, _read, seed, stubbed
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.business_statement_scaling import PURCHASES, SCREEN_READS
from tests.document_reads_support import leave_reads_waiting, take
from tests.ingestion import whatsapp_support as wa
from tests.ingestion.test_whatsapp_idle_statements import Clock
from tests.read_size_support import (  # noqa: F401
    MeteredDatabase,
    Read,
    Row,
    growth,
    meter,
    shape,
    table,
)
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

#: Receipts the Business holds at each measurement.
SIZES = (20, 100)
#: Lines each synthetic receipt prints beyond the fixture's two.
LINES = 6
PRODUCTS = (
    "Cemento gris 42.5 kg",
    "Varilla corrugada 3/8",
    "Tubo PVC 1/2 x 19 pies",
    "Pintura acrilica 1 gal",
    "Tornillo drywall 6 x 1",
    "Alambre dulce calibre 18",
)
#: The tables that hold a receipt, sized after the seed.
RECEIPT_TABLES = (
    "financial_source_connections",
    "financial_document_extractions",
    "financial_import_events",
    "financial_import_observations",
)
#: A key of a JSON column is named when it holds this share of the column.
NAMED_SHARE = 0.05
#: The first receipt uploaded after the seed. Its amount stays in the seed's range.
FRESH = 201
#: An hour of the idle worker is measured after this long, in seconds.
WARM = 300
#: A test here that runs this long, in seconds, is stuck.
STUCK_AFTER = 900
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


def printed(index: int) -> list[dict[str, Any]]:
    """The fixture's lines and ``LINES`` of this receipt's own, each priced
    under the receipt's total."""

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


#: ``SCALING_KINDS``, each receipt printing its lines.
PRINTED = tuple(_printed(kind) for kind in SCALING_KINDS)


def worker_settings() -> dict[str, str]:
    """The document worker's job settings as production runs them."""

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

    watch = threading.Timer(STUCK_AFTER, stop)
    watch.daemon = True
    watch.start()
    try:
        yield
    finally:
        watch.cancel()


@pytest.fixture
def web(people):  # noqa: ANN001, ANN201
    """The phone sends to the Business the rig seeded."""

    return people


@pytest.fixture(scope="module")
def measured() -> dict[int, list[Row]]:
    """Each size's rows, kept so the larger run can show the growth."""

    return {}


def show(capsys: pytest.CaptureFixture[str], title: str, lines: list[str]) -> None:
    with capsys.disabled():
        sys.stdout.write("".join(f"\nread-size | {line}" for line in (title, *lines)) + "\n")


def sized(owner: str) -> str:
    """Rows this owner holds in each receipt table, and one row's average
    bytes as text."""

    with psycopg.connect(shared.DSN) as db:
        found = [
            (
                name,
                *db.execute(
                    "select count(*), coalesce(avg(octet_length(t::text)), 0)::int"
                    f" from public.{name} t where user_id = %s",
                    (owner,),
                ).fetchone(),
            )
            for name in RECEIPT_TABLES
        ]
    return ", ".join(f"{name} {rows} rows of {size} B" for name, rows, size in found)


def listed(rig) -> str:  # noqa: ANN001
    """How many receipts each view of the list holds."""

    held = {
        view: len(
            rig.client.get(
                f"{API}/business/receipts", params={"view": view}, headers=rig.alice.headers
            ).json()["items"]
        )
        for view in ("inbox", "all")
    }
    return f"{held['inbox']} open of {held['all']} listed"


def _weight(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def anatomy(owner: str) -> list[str]:
    """Each JSON column of the receipt tables: about how many bytes a row of
    this owner holds in it, and the keys that hold the most, two levels deep."""

    lines = []
    with psycopg.connect(shared.DSN) as db:
        for name in RECEIPT_TABLES:
            columns = db.execute(
                "select column_name from information_schema.columns"
                " where table_schema = 'public' and table_name = %s and data_type = 'jsonb'"
                " order by ordinal_position",
                (name,),
            ).fetchall()
            for (column,) in columns:
                held = db.execute(
                    f"select {column} from public.{name}"
                    f" where user_id = %s and {column} is not null",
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
    """The calls of one walk on a seeded Business, each with what the
    database sent while it ran."""

    def __init__(self, rig, hop: MeteredDatabase) -> None:  # noqa: ANN001
        self.rig, self.meter = rig, hop
        self.rows: list[Row] = []
        self.failures: list[str] = []

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """A failure here is kept for the end, so the rest is still measured."""

        try:
            yield
        except Exception as error:  # noqa: BLE001
            self.failures.append(f"{name}: {type(error).__name__}: {error}"[:600])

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
        """One request. A read is sent twice and its second answer kept, as
        the first may open a connection."""

        first = self._send(method, path, kwargs)[0] if again else None
        read, answer, app = self._send(method, path, kwargs)
        note = ""
        if first is not None and first.counts != read.counts:
            note = f"first call: {first.statements} stmts, {first.values} B"
        self.rows.append(Row(name, read, len(answer.content), app, note))
        if answer.status_code != expect:
            self.failures.append(f"{name}: {answer.status_code} {answer.text[:300]}")
        if app > read.statements:
            self.failures.append(f"{name}: the app sent {app}, the hop saw {read.statements}")
        return answer

    @contextmanager
    def work(self, name: str) -> Iterator[None]:
        """Work outside a request, as the worker does it."""

        with self.meter.window() as read:
            try:
                yield
            finally:
                self.rows.append(Row(name, read))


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
    """The owner's actions, each on a receipt uploaded for it."""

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
    """One upload as the API serves it, then its read as the worker runs it:
    its own graph on a pool of its own."""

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
    reads = int(worker_settings()["CUADRAO_DOCUMENT_JOBS_MAX_READS"])
    with TimedConnectionPool(shared.DSN, budget_for(shared.DSN).worker(reads)) as own:
        own.wait()
        worker = postgres_documents_service(own, rig.documents.store.objects, rig.stub)
        attempt = take(worker, rig.alice.id, receipt)
        assert attempt is not None, "the upload left no read waiting"
        with walk.work("worker: one uploaded receipt read and built"):
            outcome = asyncio.run(run_attempt(worker, receipt, attempt))
    assert outcome == "prepared", outcome


def whatsapp_arrival(walk: Walk, request: pytest.FixtureRequest) -> None:
    """The Business gets its RNC, then a linked person sends one photo: the
    webhook takes the message, the download pass saves the file, and its read
    lands it in the Business. Replies are off, as the phone fixture sets them."""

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
        walk.rows.append(Row(name, read, app=sum(counted(line)[0] for line in lines)))

    async def downloaded(**kwargs: Any) -> int:
        with walk.work("worker: WhatsApp download pass, one photo"):
            return await download(**kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(uploader, "_post_phone_message", posted)
        patch.setattr(intake, "download_due", downloaded)
        source = send(wa.ALICE_PHONE, wa.RECEIPT_PNG + b"\x17")
    service = documents_service()
    attempt = take(service, rig.alice.id, source)
    assert attempt is not None, "the photo left no read waiting"
    with walk.work("worker: one WhatsApp photo read and landed"):
        outcome = asyncio.run(run_attempt(service, source, attempt))
    assert outcome == "prepared", outcome


def test_the_meter_counts_what_the_database_sends(meter: MeteredDatabase) -> None:  # noqa: F811
    with psycopg.connect(shared.DSN, autocommit=True) as db:
        wide = "select repeat('x', 1000) as wide, null::text as empty from generate_series(1, 3)"
        with meter.window() as read:
            db.execute(wide)
        assert (read.counts, read.opened) == ((1, 3, 3000), 0)
        assert read.by_statement[shape(wide)].columns == {"wide": 3000}
        # A row is its type, its length, a count of two values, their two
        # lengths and the one value that is not null.
        assert 3 * 1015 < read.wire < 3 * 1015 + 400
        with meter.window() as read, db.pipeline():
            db.execute("select 'ab'")
            db.execute("select %s::text from generate_series(1, 2)", ("cde",))
        assert read.counts == (2, 3, 8)
        with meter.window() as read:
            for _ in range(2):
                db.execute("select %s::int + 1", (1,), prepare=True)
        assert read.by_statement[shape("select %s::int + 1")].counts == (2, 2, 2)
    assert meter.lost is None, meter.lost
    assert not meter.strays, meter.strays


@pytest.mark.parametrize("size", SIZES)
def test_what_each_screen_action_and_job_is_sent(
    meter: MeteredDatabase,  # noqa: F811
    production_rig,  # noqa: ANN001, F811
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
    measured: dict[int, list[Row]],
    size: int,
) -> None:
    walk, seeded = Walk(production_rig, meter), "the seed failed"
    try:
        kinds = seed(walk.rig, walk.rig.alice, size, workers=3, kinds=PRINTED)
        seeded = f"{listed(walk.rig)}; {sized(walk.rig.alice.id)}"
        with walk.step("screens"):
            screens(walk, first_of_each_kind(kinds))
        with walk.step("changes"):
            changes(walk)
        with walk.step("upload and read"):
            upload_and_read(walk)
        with walk.step("WhatsApp arrival"):
            whatsapp_arrival(walk, request)
    finally:
        measured[size] = walk.rows
        title = f"{size} receipts, each printing {LINES + 2} lines; {seeded}"
        show(capsys, title, table(walk.rows, meter.sites))
        if size == SIZES[-1] and SIZES[0] in measured:
            show(
                capsys,
                f"from {SIZES[0]} to {SIZES[-1]} receipts",
                growth(measured[SIZES[0]], walk.rows, SIZES[-1] - SIZES[0]),
            )
            show(capsys, "the JSON columns of a receipt", anatomy(walk.rig.alice.id))
    assert meter.lost is None, meter.lost
    assert not meter.strays, meter.strays
    assert not walk.failures, walk.failures


@pytest.mark.asyncio
async def test_what_an_idle_worker_is_sent_in_an_hour(
    meter: MeteredDatabase,  # noqa: F811
    production_env: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The production worker with nothing to do, on a simulated clock. Nothing
    it does may reach outside the database."""

    asked: list[str] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        raise AssertionError("the idle worker reached outside the database")

    for name, value in worker_settings().items():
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
            (f"worker idle: its first {WARM} seconds", WARM),
            ("worker idle: one hour after them", WARM + 3600),
        ):
            with meter.window() as read:
                await clock.advance_to(until)
            rows.append(Row(name, read))
    finally:
        show(capsys, f"idle worker, settings {worker_settings()}", table(rows, meter.sites, 12))
        handlers[signal.SIGTERM]()
        await worker
    assert meter.lost is None, meter.lost
    assert not meter.strays, meter.strays
    assert not asked, asked
    assert rows[-1].read.statements and not rows[-1].read.files
