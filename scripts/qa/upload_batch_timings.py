"""Wall time from the first send to the last saved receipt while one person
uploads a batch as the web does: ``--lanes`` files in flight, a 429 waited out
and sent again. Each upload queues its read and no read runs, so no model is
called and the time is the upload's alone. ``--db-ms`` is added to
every database round trip and ``--storage-ms`` to every object write, as a
hosted database and bucket would. The pools take the transaction-mode sizes
the hosted services run with. Written as JSON.

Needs a throwaway local Supabase exported as ``ARGUS_DISPOSABLE_DATABASE_URL``
and ``ARGUS_LOCAL_SUPABASE_*``:

    poetry run python -m scripts.qa.upload_batch_timings temp/upload-batch.json --lanes 4
"""

from __future__ import annotations

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
from statistics import median
from time import perf_counter, sleep
from uuid import uuid4

import pytest
from argus.api import business_database
from argus.domain import connection_budget, postgres_history_reader
from faker import Faker

from scripts.qa.hot_route_timings import _Report, distant, lock_timing
from tests import test_business_request_statements_postgres as statements
from tests.document_reads_support import leave_reads_waiting
from tests.test_business_request_statements_postgres import access_lines
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig
__all__ = ["distant", "listos_rig", "people", "rig"]


@pytest.fixture(autouse=True)
def hosted_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    """The local database has no transaction pooler port to choose them by."""

    for module in (business_database, postgres_history_reader):
        monkeypatch.setattr(module, "budget_for", lambda _url: connection_budget.TRANSACTION)

FILE_BYTES = 400_000


def _receipts(count: int) -> list[bytes]:
    """Synthetic PDFs of a phone photo's size, each with its own bytes."""

    fake = Faker("es")
    fake.seed_instance(2633)
    return [
        b"%PDF-1.4\n" + fake.sentence().encode() + fake.binary(length=FILE_BYTES)
        for _ in range(count)
    ]


def test_upload_batch(distant, rig, monkeypatch, report_path: Path) -> None:  # noqa: ANN001
    files = int(os.environ["UPLOAD_BATCH_FILES"])
    lanes = int(os.environ["UPLOAD_BATCH_LANES"])
    storage_seconds = int(os.environ["UPLOAD_BATCH_STORAGE_MS"]) / 1000
    distant.delay = int(os.environ["UPLOAD_BATCH_DB_MS"]) / 1000
    leave_reads_waiting(monkeypatch)
    objects = rig.documents.store.objects
    put = objects.put

    def distant_put(path: str, content: bytes, media_type: str) -> None:
        sleep(storage_seconds)
        put(path, content, media_type)

    monkeypatch.setattr(objects, "put", distant_put)
    waiting: Queue[bytes] = Queue()
    for content in _receipts(files):
        waiting.put(content)
    saved: list[str] = []
    request_ms: list[float] = []
    limited = 0

    def lane() -> None:
        nonlocal limited
        while True:
            try:
                content = waiting.get_nowait()
            except Empty:
                return
            key = str(uuid4())
            while True:
                started = perf_counter()
                answer = rig.client.post(
                    f"{API}/business/receipts",
                    content=content,
                    headers={
                        **rig.alice.headers,
                        "Content-Type": "application/pdf",
                        "Idempotency-Key": key,
                        "X-Document-Filename": "recibo.pdf",
                    },
                )
                if answer.status_code != 429:
                    break
                limited += 1
                sleep(float(answer.headers["Retry-After"]))
            assert answer.status_code == 200, answer.text
            request_ms.append((perf_counter() - started) * 1000)
            saved.append(answer.json()["id"])

    started = perf_counter()
    with lock_timing(), access_lines() as lines, ThreadPoolExecutor(lanes) as pool:
        for running in [pool.submit(lane) for _ in range(lanes)]:
            running.result()
    wall = perf_counter() - started
    uploads = [line for line in lines if "status=200" in line]

    def step(name: str) -> int:
        return round(
            median(
                int(found.group(1)) if (found := re.search(rf"{name}=(\d+)", line)) else 0
                for line in uploads
            )
        )

    assert len(set(saved)) == files, (len(set(saved)), files)
    report_path.write_text(
        json.dumps(
            {
                "files": files,
                "file_bytes": FILE_BYTES,
                "lanes": lanes,
                "business_pool": connection_budget.TRANSACTION.business.max_size,
                "db_round_trip_ms": distant.delay * 1000,
                "storage_added_ms": storage_seconds * 1000,
                "wall_s": round(wall, 2),
                "files_per_second": round(files / wall, 2),
                "request_p50_ms": round(median(request_ms)),
                "request_max_ms": round(max(request_ms)),
                "answers_429": limited,
                "per_request_p50": {
                    name: step(name)
                    for name in ("db_wait_ms", "db_query_ms", "db_queries", "lock_ms")
                },
            },
            indent=1,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    parser.add_argument("--files", type=int, default=50)
    parser.add_argument("--lanes", type=int, default=4)
    parser.add_argument("--db-ms", type=int, default=24)
    parser.add_argument("--storage-ms", type=int, default=150)
    args = parser.parse_args()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    os.environ.update(
        UPLOAD_BATCH_FILES=str(args.files),
        UPLOAD_BATCH_LANES=str(args.lanes),
        UPLOAD_BATCH_DB_MS=str(args.db_ms),
        UPLOAD_BATCH_STORAGE_MS=str(args.storage_ms),
    )
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Report(report)],
    )
    if code != 0 or not report.exists():
        raise SystemExit(f"no upload report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
