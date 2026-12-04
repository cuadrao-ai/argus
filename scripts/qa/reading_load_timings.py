"""Request p50 and p95, and the share of active database backends waiting
for the Business owner lock, while one person uploads receipts with reading
on and the worker reads them through a provider stub that takes 5 s. The web
reloads its Business reads meanwhile. Every database round trip takes 24 ms
more, as in the #2696 load runs. Written as JSON.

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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter, sleep
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlunsplit

import pytest
from psycopg import Connection
from psycopg_pool import ConnectionPool

from scripts.qa.hot_route_timings import RELOAD, _Report, distant, lock_timing
from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business_list_mix import MixStub, _read
from tests.document_reads_support import leave_reads_waiting, read_receipt
from tests.test_business_reading_setting_postgres import _reading
from tests.test_business_request_statements_postgres import access_lines
from tests.test_business_scope_switch_routes_postgres import API
from workflows.document_job import postgres_documents_service

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig
__all__ = ["distant", "listos_rig", "people", "rig"]

FILES = 15
PROVIDER_SECONDS = 5.0
MAX_READS = 3
ROUND_TRIP_SECONDS = 0.024
RELOAD_EVERY_SECONDS = 2.0


class SlowProvider(MixStub):
    async def extract(self, *, before_request=None, **kwargs: Any):  # noqa: ANN001, ANN201
        if before_request is not None:
            await before_request()
        await asyncio.sleep(PROVIDER_SECONDS)
        return await super().extract(**kwargs)


class LockWaits:
    """Samples active client backends every 50 ms: how many wait for this
    Business's owner lock, and how many wait for any advisory lock."""

    def __init__(self, dsn: str, owner_id: str) -> None:
        self.dsn, self.owner_id = dsn, owner_id
        self.active = self.owner = self.advisory = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        with Connection.connect(self.dsn, autocommit=True) as db:
            while not self.stop.wait(0.05):
                active, owner, advisory = db.execute(
                    "with key as (select hashtextextended(%s, 0) as k)"
                    " select count(*),"
                    " count(*) filter (where exists (select 1 from pg_locks l, key"
                    "  where l.pid=a.pid and not l.granted and l.locktype='advisory'"
                    "  and l.classid=((key.k >> 32) & 4294967295)::oid"
                    "  and l.objid=(key.k & 4294967295)::oid)),"
                    " count(*) filter (where a.wait_event_type='Lock' and a.wait_event='advisory')"
                    " from pg_stat_activity a where a.state='active'"
                    " and a.backend_type='client backend' and a.pid<>pg_backend_pid()"
                    " and a.datname=current_database()",
                    (f"financial_import:{self.owner_id}",),
                ).fetchone()
                self.active += active
                self.owner += owner
                self.advisory += advisory

    def __enter__(self) -> LockWaits:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop.set()
        self.thread.join()


def _numbers(lines: list[str]) -> dict:
    durations = [int(re.search(r"duration_ms=(\d+)", line).group(1)) for line in lines]
    locks = [
        int(m.group(1)) if (m := re.search(r"lock_ms=(\d+)", line)) else 0 for line in lines
    ]
    waits = [
        int(m.group(1)) if (m := re.search(r"db_wait_ms=(\d+)", line)) else 0
        for line in lines
    ]
    cuts = quantiles(durations, n=20) if len(durations) > 1 else durations * 19
    return {
        "n": len(durations),
        "p50_ms": median(durations),
        "p95_ms": cuts[18],
        "max_ms": max(durations),
        "lock_ms_share": round(sum(locks) / max(1, sum(durations)), 3),
        "db_wait_p50_ms": median(waits),
    }


def test_reading_load(distant, rig, monkeypatch, report_path: Path) -> None:  # noqa: ANN001
    person = SimpleNamespace(client=rig.client, alice=rig.alice)
    assert _reading(person, True).status_code == 200
    provider = SlowProvider()
    rig.stub = provider
    monkeypatch.setattr(rig.documents, "extractor", provider)
    leave_reads_waiting(monkeypatch)
    distant.delay = ROUND_TRIP_SECONDS
    owner = rig.alice.headers
    uploaded: queue.Queue[str | None] = queue.Queue()
    outcomes: list[str | None] = []
    read_ms: list[float] = []

    async def reads(pool: ConnectionPool) -> None:
        graph = postgres_documents_service(pool, rig.documents.store.objects, provider)
        cap = asyncio.Semaphore(MAX_READS)

        async def one(receipt_id: str) -> None:
            async with cap:
                started = perf_counter()
                outcomes.append(await read_receipt(graph, rig.alice.id, receipt_id))
                read_ms.append((perf_counter() - started) * 1000)

        running = []
        while (receipt_id := await asyncio.to_thread(uploaded.get)) is not None:
            running.append(asyncio.create_task(one(receipt_id)))
        await asyncio.gather(*running)

    failures: list[BaseException] = []

    def worker() -> None:
        try:
            with ConnectionPool(
                shared.DSN, min_size=1, max_size=MAX_READS + 1,
                kwargs={"prepare_threshold": None},
            ) as pool:
                asyncio.run(reads(pool))
        except BaseException as error:  # noqa: BLE001
            failures.append(error)

    done = threading.Event()
    latest: list[str] = []

    def web() -> None:
        with ThreadPoolExecutor(len(RELOAD) + 1) as pool:
            while not done.wait(RELOAD_EVERY_SECONDS):
                opened = [(f"/business/receipts/{latest[-1]}", {})] if latest else []
                list(
                    pool.map(
                        lambda read: rig.client.get(
                            f"{API}{read[0]}", params=read[1], headers=owner
                        ),
                        [*RELOAD, *opened],
                    )
                )

    started = perf_counter()
    with lock_timing(), access_lines() as lines, LockWaits(
        urlunsplit(distant.target), rig.alice.id
    ) as waits:
        reader = threading.Thread(target=worker)
        reloads = threading.Thread(target=web)
        reader.start()
        reloads.start()
        for index in range(FILES):
            receipt_id = _read(rig, rig.alice, 1000 + index, lambda i, d: {})
            latest.append(receipt_id)
            uploaded.put(receipt_id)
        uploaded.put(None)
        reader.join(600)
        sleep(RELOAD_EVERY_SECONDS)
        done.set()
        reloads.join(120)
    wall = perf_counter() - started

    assert not failures, failures
    assert outcomes == ["prepared"] * FILES, outcomes
    requests = [line for line in lines if "status=200" in line]
    assert len(requests) == len(lines), [line for line in lines if "status=200" not in line]
    report = {
        "files": FILES,
        "provider_seconds": PROVIDER_SECONDS,
        "round_trip_ms": ROUND_TRIP_SECONDS * 1000,
        "wall_s": round(wall, 1),
        "read_p50_ms": median(read_ms),
        "owner_lock_wait_share": round(waits.owner / max(1, waits.active), 3),
        "any_advisory_wait_share": round(waits.advisory / max(1, waits.active), 3),
        "active_backend_samples": waits.active,
        "requests": _numbers(requests),
    }
    for read in sorted({re.search(r"method=\S+ route=\S+", line).group(0) for line in requests}):
        report[read] = _numbers([line for line in requests if f"{read} " in line])
    report_path.write_text(json.dumps(report, indent=1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    report = parser.parse_args().report.resolve()
    report.unlink(missing_ok=True)
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Report(report)],
    )
    if code != 0 or not report.exists():
        raise SystemExit(f"no load report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
