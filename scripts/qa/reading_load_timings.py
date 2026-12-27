"""Request p50 and p95, and the share of active database backends waiting
for the Business owner lock, while two people use one Business with reading
on. Its owner uploads receipts from the web. A person who prepares in it
sends WhatsApp files, which arrive held in that person's own space and land
in the Business once read. The worker reads each file through a provider stub
that takes 5 s. Both people reload their Business reads and open a record
meanwhile, 2 s after their last reload answered. With ``--reload-every`` each
person starts a reload at that fixed pace instead, answered or not, so a
faster build gets no more reloads than a slower one. ``--db-ms`` is added to
every database round trip and ``--storage-ms`` to every storage call, as a
hosted database and bucket would. The pools take the transaction-mode sizes
the hosted services run with. The report also says what was lost and what was
charged. Written as JSON.

Needs a throwaway local Supabase exported as ``ARGUS_DISPOSABLE_DATABASE_URL``
and ``ARGUS_LOCAL_SUPABASE_*``:

    poetry run python -m scripts.qa.reading_load_timings temp/reading-load.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import queue
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter, sleep
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlunsplit
from uuid import uuid4

import pytest
from argus.api.documents import dispatch_preparation
from argus.domain import connection_budget
from argus.domain.ingestion.whatsapp import landing
from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles
from argus.domain.owner_scope import PERSONAL
from psycopg import Connection
from psycopg_pool import ConnectionPool

from scripts.qa.hot_route_timings import RELOAD, distant, lock_timing
from scripts.qa.upload_batch_timings import hosted_pools
from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests import test_whatsapp_adopt_postgres as adopt
from tests import test_whatsapp_held_files_postgres as held
from tests.business_list_mix import MixStub, _read, stubbed
from tests.document_reads_support import leave_reads_waiting, read_receipt
from tests.ingestion.whatsapp_link_support import prepare_phone_business
from tests.ingestion.whatsapp_support import ENV as WHATSAPP
from tests.test_business_request_statements_postgres import access_lines
from tests.test_business_scope_switch_routes_postgres import API, _as
from workflows.document_job import postgres_documents_service

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig
__all__ = ["distant", "hosted_pools", "listos_rig", "people", "rig"]


@pytest.fixture
def storage_watch() -> None:
    """A timing run is not watched: the watch of
    ``tests/owner_lock_storage.py`` asks the database questions of its own."""


PROVIDER_SECONDS = 5.0
MAX_READS = 3
RELOAD_EVERY_SECONDS = 2.0
#: Reloads of one person that may overlap at a fixed pace.
RELOADS_AT_ONCE = 4
#: Reloads with nothing else running, once every file is read and landed.
RELOADS_AT_REST = 3
#: Passes of the worker's landing sweep before a file counts as not landed.
LANDING_PASSES = 3
STORAGE_CALLS = ("put", "get", "exists", "copy", "delete", "remove")
#: The name the worker's connections carry, so its lock waits can be told apart.
WORKER = "reading-load-worker"


class SlowProvider(MixStub):
    async def extract(self, *, before_request=None, **kwargs: Any):  # noqa: ANN001, ANN201
        if before_request is not None:
            await before_request()
        await asyncio.sleep(PROVIDER_SECONDS)
        return await super().extract(**kwargs)


class LockWaits:
    """Samples active client backends every 50 ms: how many wait for the
    owner lock of the Business's owner, of the sender, or for any advisory
    lock, and how many of the first two are the worker's."""

    EVERY = 0.05
    _WAITS = (
        " exists (select 1 from pg_locks l where l.pid=a.pid and not l.granted"
        " and l.locktype='advisory'"
        " and l.classid=((hashtextextended(%s, 0) >> 32) & 4294967295)::oid"
        " and l.objid=(hashtextextended(%s, 0) & 4294967295)::oid)"
    )

    def __init__(self, dsn: str, owner_id: str, sender_id: str) -> None:
        self.dsn = dsn
        self.keys = [f"financial_import:{who}" for who in (owner_id, owner_id, sender_id, sender_id)]
        self.active = self.owner = self.sender = self.advisory = self.worker = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        with Connection.connect(self.dsn, autocommit=True) as db:
            while not self.stop.wait(self.EVERY):
                active, owner, sender, advisory, worker = db.execute(
                    "with a as (select a.application_name, a.wait_event_type, a.wait_event,"
                    f"{self._WAITS} as owner,{self._WAITS} as sender"
                    " from pg_stat_activity a where a.state='active'"
                    " and a.backend_type='client backend' and a.pid<>pg_backend_pid()"
                    " and a.datname=current_database())"
                    " select count(*), count(*) filter (where owner),"
                    " count(*) filter (where sender),"
                    " count(*) filter (where wait_event_type='Lock' and wait_event='advisory'),"
                    " count(*) filter (where (owner or sender) and application_name=%s) from a",
                    (*self.keys, WORKER),
                ).fetchone()
                self.active += active
                self.owner += owner
                self.sender += sender
                self.advisory += advisory
                self.worker += worker

    def __enter__(self) -> LockWaits:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop.set()
        self.thread.join()


def _spread(values: list[float]) -> dict:
    cuts = quantiles(values, n=20) if len(values) > 1 else values * 19
    return {
        "n": len(values),
        "p50_ms": round(median(values)),
        "p95_ms": round(cuts[18]),
        "max_ms": round(max(values)),
    }


def _numbers(lines: list[str]) -> dict:
    durations = [int(re.search(r"duration_ms=(\d+)", line).group(1)) for line in lines]
    locks = [
        int(m.group(1)) if (m := re.search(r"lock_ms=(\d+)", line)) else 0 for line in lines
    ]
    waits = [
        int(m.group(1)) if (m := re.search(r"db_wait_ms=(\d+)", line)) else 0
        for line in lines
    ]
    return {
        **_spread(durations),
        "lock_ms_share": round(sum(locks) / max(1, sum(durations)), 3),
        "db_wait_p50_ms": median(waits),
    }


def _by_read(lines: list[str]) -> dict:
    """The numbers of the requests that answered 200, all and by read."""

    answered = [line for line in lines if "status=200" in line]
    reads = sorted({re.search(r"method=\S+ route=\S+", line).group(0) for line in answered})
    return {
        "requests": _numbers(answered) if answered else {},
        **{read: _numbers([line for line in answered if f"{read} " in line]) for read in reads},
    }


def _slowed(monkeypatch: pytest.MonkeyPatch, objects: Any, seconds: float) -> None:
    """Every storage call of ``objects`` takes ``seconds`` more."""

    def later(call: Any) -> Any:
        def called(*args: Any, **kwargs: Any) -> Any:
            sleep(seconds)
            return call(*args, **kwargs)

        return called

    for name in STORAGE_CALLS:
        monkeypatch.setattr(objects, name, later(getattr(objects, name)))


def _timed(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> list[float]:
    """How long each call of ``owner.name`` takes from here on, in ms."""

    call, taken = getattr(owner, name), []

    def called(*args: Any, **kwargs: Any) -> Any:
        started = perf_counter()
        try:
            return call(*args, **kwargs)
        finally:
            taken.append((perf_counter() - started) * 1000)

    monkeypatch.setattr(owner, name, called)
    return taken


def _phone(pool: ConnectionPool, rig, service) -> SimpleNamespace:  # noqa: ANN001
    """Bob's linked phone. A read that names the RNC of Alice's Business,
    where Bob prepares, routes his file to it."""

    prepare_phone_business(pool, rig.alice.space_id, rig.alice.id)
    with pool.connection() as db:
        rnc = db.execute(
            "select business_rnc from public.spaces where id=%s", (rig.alice.space_id,)
        ).fetchone()[0]
    phone = SimpleNamespace(
        pool=pool,
        owner=rig.bob.id,
        now=datetime.now(timezone.utc),
        service=service,
        files=PostgresHeldFiles(service.store),
        rnc=rnc,
    )
    held.link_sender(phone)
    return phone


def _whatsapp_file(phone: SimpleNamespace, content: bytes) -> str:
    """One file as a linked phone's arrival leaves it: held in the sender's
    own space, its read waiting for the worker. Its connection there."""

    message = uuid4().bytes * 2

    async def capture() -> str:
        result = await phone.service.upload(
            user_id=phone.owner,
            content=content,
            filename="recibo.png",
            media_type="image/png",
            consent=True,
            scope=PERSONAL,
            on_capture=phone.files.capture(
                user_id=phone.owner,
                sender_link_id=phone.sender_link_id,
                provider_message_key=message,
                reason=None,
                now=phone.now,
            ),
        )
        await dispatch_preparation(
            phone.service, phone.owner, result.connection_id, scope=PERSONAL
        )
        return result.connection_id

    connection_id = asyncio.run(capture())
    adopt.inbound(
        phone,
        SimpleNamespace(
            provider_message_key=message,
            sender_link_id=phone.sender_link_id,
            connection_id=connection_id,
        ),
    )
    return connection_id


def _reads(rig, headers: dict) -> list[tuple[str, dict]]:  # noqa: ANN001
    """The Business reads this person's role may make. The inbox is first."""

    return [
        read
        for read in RELOAD
        if rig.client.get(f"{API}{read[0]}", params=read[1], headers=headers).status_code
        != 403
    ]


def _reload(rig, headers: dict, reads: list[tuple[str, dict]]) -> None:  # noqa: ANN001
    """One person's reload: every Business read at once, then the first
    record of the inbox opened and marked as seen, as the web does."""

    with ThreadPoolExecutor(len(reads)) as pool:
        answers = list(
            pool.map(
                lambda read: rig.client.get(f"{API}{read[0]}", params=read[1], headers=headers),
                reads,
            )
        )
    inbox = answers[0]
    if inbox.status_code != 200 or not inbox.json()["items"]:
        return
    receipt = f"{API}/business/receipts/{inbox.json()['items'][0]['id']}"
    opened = rig.client.get(receipt, headers=headers)
    if opened.status_code == 200:
        cursor = opened.json()["activity"]["completion_cursor"] or "0" * 64
        rig.client.post(f"{receipt}/read", json={"completion_cursor": cursor}, headers=headers)


def _left(pool: ConnectionPool, objects: Any, rig, phone: SimpleNamespace) -> dict:  # noqa: ANN001
    """What the burst left: the WhatsApp files as their Business holds them,
    and the reads charged."""

    with pool.connection() as db:
        files = db.execute(
            "select h.state, h.assigned_space_id::text, d.draft->>'status', d.source_path"
            " from public.whatsapp_held_files h"
            " left join public.financial_document_extractions d"
            " on d.connection_id=h.assigned_connection_id and d.batch is not null"
            " where h.user_id=%s",
            (phone.owner,),
        ).fetchall()
        business, sender = (
            db.execute(query, (key,)).fetchone()[0]
            for query, key in (
                (
                    "select coalesce(sum(reads),0) from public.business_read_daily_usage"
                    " where business_id=%s",
                    rig.alice.space_id,
                ),
                (
                    "select coalesce(sum(reads),0) from public.whatsapp_held_read_usage"
                    " where user_id=%s",
                    phone.owner,
                ),
            )
        )
    landed = sum(
        state == "assigned"
        and space == rig.alice.space_id
        and status == "review_ready"
        and path is not None
        and objects.exists(path)
        for state, space, status, path in files
    )
    return {
        "whatsapp_files_landed": landed,
        "reads_charged_to_the_business": int(business),
        "reads_charged_to_the_sender": int(sender),
    }


def test_reading_load(distant, rig, monkeypatch, report_path: Path, load) -> None:  # noqa: ANN001
    for name, value in WHATSAPP.items():
        monkeypatch.setenv(name.replace("ARGUS_", "CUADRAO_", 1), value)
    provider = SlowProvider()
    rig.stub = provider
    monkeypatch.setattr(rig.documents, "extractor", provider)
    leave_reads_waiting(monkeypatch)
    objects = rig.documents.store.objects
    arrivals: queue.Queue[tuple[str, str] | None] = queue.Queue()
    outcomes: Counter[str] = Counter()
    read_ms: list[float] = []
    waited: set[str] = set()
    failures: list[BaseException] = []
    borrows: list[list[float]] = []
    budget = connection_budget.TRANSACTION.worker(MAX_READS)

    async def reads(pool: ConnectionPool) -> None:
        graph = postgres_documents_service(pool, objects, provider)
        cap = asyncio.Semaphore(MAX_READS)

        async def one(user_id: str, connection_id: str) -> None:
            async with cap:
                started = perf_counter()
                try:
                    outcome = await read_receipt(graph, user_id, connection_id)
                except Exception as error:  # noqa: BLE001
                    outcome = type(error).__name__
                outcomes[str(outcome)] += 1
                read_ms.append((perf_counter() - started) * 1000)

        running = []
        while (arrived := await asyncio.to_thread(arrivals.get)) is not None:
            running.append(asyncio.create_task(one(*arrived)))
        await asyncio.gather(*running)
        for _ in range(LANDING_PASSES):
            found = await asyncio.to_thread(landing.land_owed, graph)
            if not found:
                break
            waited.update(found)

    def worker() -> None:
        try:
            with ConnectionPool(
                shared.DSN,
                min_size=budget.min_size,
                max_size=budget.max_size,
                timeout=budget.timeout,
                kwargs={"prepare_threshold": None, "application_name": WORKER},
            ) as pool:
                borrows.append(_timed(monkeypatch, pool, "getconn"))
                asyncio.run(reads(pool))
        except BaseException as error:  # noqa: BLE001
            failures.append(error)

    done = threading.Event()

    def web(headers: dict, reads: list[tuple[str, dict]]) -> None:
        try:
            if load.reload_every is None:
                while not done.wait(RELOAD_EVERY_SECONDS):
                    _reload(rig, headers, reads)
                return
            with ThreadPoolExecutor(RELOADS_AT_ONCE) as paced:
                started = []
                while not done.wait(load.reload_every):
                    started.append(paced.submit(_reload, rig, headers, reads))
            for reload in started:
                reload.result()
        except BaseException as error:  # noqa: BLE001
            failures.append(error)

    with ConnectionPool(shared.DSN, min_size=0, max_size=2) as own:
        phone = _phone(own, rig, postgres_documents_service(own, objects, provider))
        land_ms = _timed(monkeypatch, landing, "land")
        capture_ms: list[float] = []
        users = [
            (headers, _reads(rig, headers))
            for headers in (rig.alice.headers, _as(rig.bob, rig.grant_a))
        ]
        _slowed(monkeypatch, objects, load.storage_ms / 1000)
        distant.delay = load.db_ms / 1000

        def whatsapp() -> None:
            try:
                for index in range(load.whatsapp_files):
                    content = stubbed(
                        rig, 5000 + index, lambda i, d: {"buyer_rnc": phone.rnc}
                    )
                    started = perf_counter()
                    connection_id = _whatsapp_file(phone, content)
                    capture_ms.append((perf_counter() - started) * 1000)
                    arrivals.put((phone.owner, connection_id))
            except BaseException as error:  # noqa: BLE001
                failures.append(error)

        started = perf_counter()
        with lock_timing(), LockWaits(urlunsplit(distant.target), rig.alice.id, phone.owner) as waits:
            with access_lines() as lines:
                reader = threading.Thread(target=worker)
                sender = threading.Thread(target=whatsapp)
                reloads = [threading.Thread(target=web, args=who) for who in users]
                for thread in (reader, sender, *reloads):
                    thread.start()
                for index in range(load.web_files):
                    arrivals.put((rig.alice.id, _read(rig, rig.alice, 1000 + index, lambda i, d: {})))
                sender.join(600)
                arrivals.put(None)
                reader.join(600)
                done.set()
                for thread in reloads:
                    thread.join(120)
            wall = perf_counter() - started
            with access_lines() as at_rest:
                for _ in range(RELOADS_AT_REST):
                    for who in users:
                        _reload(rig, *who)
        left = _left(own, objects, rig, phone)

    files = load.web_files + load.whatsapp_files
    failed = Counter(
        re.search(r"method=\S+ route=\S+ status=\d+", line).group(0)
        for line in lines
        if "status=200" not in line
    )
    report = {
        "web_files": load.web_files,
        "whatsapp_files": load.whatsapp_files,
        "provider_seconds": PROVIDER_SECONDS,
        "reload_every_s": load.reload_every,
        "db_round_trip_ms": load.db_ms,
        "storage_added_ms": load.storage_ms,
        "business_pool": connection_budget.TRANSACTION.business.max_size,
        "worker_pool": budget.max_size,
        "wall_s": round(wall, 1),
        "errors": [repr(error) for error in failures],
        "failed_requests": dict(failed),
        "read_outcomes": dict(outcomes),
        "provider_calls": len(provider.calls),
        "files_read_twice": len(provider.calls) - len(set(provider.calls)),
        **left,
        "landings_that_waited_for_a_sweep": len(waited),
        "read_ms": _spread(read_ms) if read_ms else {},
        "land_ms": _spread(land_ms) if land_ms else {},
        "whatsapp_capture_ms": _spread(capture_ms) if capture_ms else {},
        "worker_waited_for_a_connection_s": round(sum(map(sum, borrows)) / 1000, 1),
        "worker_waited_for_an_owner_lock_s": round(waits.worker * waits.EVERY, 1),
        "owner_lock_wait_share": round(waits.owner / max(1, waits.active), 3),
        "sender_lock_wait_share": round(waits.sender / max(1, waits.active), 3),
        "any_advisory_wait_share": round(waits.advisory / max(1, waits.active), 3),
        "active_backend_samples": waits.active,
        **_by_read(lines),
        "at_rest": _by_read(at_rest),
    }
    report_path.write_text(json.dumps(report, indent=1))

    assert not failures, failures
    assert not failed, failed
    assert outcomes == {"prepared": files}, outcomes
    assert report["provider_calls"] == files and not report["files_read_twice"], report
    assert left["whatsapp_files_landed"] == load.whatsapp_files, left
    assert (
        left["reads_charged_to_the_business"] + left["reads_charged_to_the_sender"] == files
    ), left


class _Run:
    """Hands the report path and the load's numbers to the run as fixtures."""

    def __init__(self, report: Path, load: argparse.Namespace) -> None:
        self.report, self.numbers = report, load

    @pytest.fixture
    def report_path(self) -> Path:
        return self.report

    @pytest.fixture
    def load(self) -> argparse.Namespace:
        return self.numbers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    parser.add_argument("--web-files", type=int, default=5)
    parser.add_argument("--whatsapp-files", type=int, default=20)
    parser.add_argument("--db-ms", type=int, default=24)
    parser.add_argument("--storage-ms", type=int, default=150)
    parser.add_argument("--reload-every", type=float, default=None)
    args = parser.parse_args()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Run(report, args)],
    )
    if not report.exists():
        raise SystemExit(f"no load report written (pytest exit code {int(code)})")
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
