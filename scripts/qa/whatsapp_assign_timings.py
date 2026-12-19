"""What assigning one held WhatsApp file costs, in its two steps: the request
that answers the person (``DocumentsService.adopt``) and the worker's landing
(``whatsapp.landing.land``). For each: database round trips, storage calls
and bytes moved, wall time and how long the locks are held, by step, on real
Postgres with the test object store. ``--db-ms`` is added to every database
round trip and ``--storage-ms`` to every storage call, plus ``--mib-ms`` for
each MiB a call moves, as a hosted database and bucket would. Written as JSON.

Needs a throwaway local database exported as ``ARGUS_DISPOSABLE_DATABASE_URL``:

    poetry run python -m scripts.qa.whatsapp_assign_timings temp/wa-assign.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import struct
import sys
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from time import perf_counter, sleep
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from argus.domain.connection_budget import TRANSACTION
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.ingestion.whatsapp.landing import land
from faker import Faker

from scripts.qa.hot_route_timings import DistantDatabase
from tests import test_financial_accounts_postgres as shared
from tests import test_whatsapp_adopt_postgres as adopt
from tests.ingestion.whatsapp_link_support import prepare_phone_business
from tests.ingestion.whatsapp_support import RECEIPT_PNG
from tests.test_business_spaces_migration_postgres import owned_space

actions, users = adopt.actions, adopt.users
desk, sender = adopt.desk, adopt.sender
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark
__all__ = ["actions", "desk", "pool", "sender", "users"]


class CountingDatabase(DistantDatabase):
    """Counts each connection's round trips on the wire: the database ends
    every one with a ReadyForQuery message, however many statements the
    client sent together. Connections are told apart by the client's port.
    Clients connect unencrypted, so every byte it answers is a message."""

    def __init__(self, dsn: str) -> None:
        super().__init__(dsn)
        self.dsn += ("&" if "?" in self.dsn else "?") + "sslmode=disable&gssencmode=disable"
        self.round_trips: dict[int, int] = defaultdict(int)

    async def _connect(self, client_reader, client_writer) -> None:  # noqa: ANN001
        port = client_writer.get_extra_info("peername")[1]
        write, pending = client_writer.write, bytearray()

        def answer(data: bytes) -> None:
            pending.extend(data)
            while len(pending) >= 5:
                size = 1 + struct.unpack("!I", pending[1:5])[0]
                if len(pending) < size:
                    break
                self.round_trips[port] += pending[:1] == b"Z"
                del pending[:size]
            write(data)

        client_writer.write = answer
        await super()._connect(client_reader, client_writer)

    def trips(self, connection: Any) -> int:
        """Round trips so far on the socket of this psycopg connection."""

        with socket.socket(fileno=os.dup(connection.fileno())) as local:
            return self.round_trips[local.getsockname()[1]]


@pytest.fixture
def distant(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    hop = CountingDatabase(shared.DSN)
    monkeypatch.setattr(shared, "DSN", hop.dsn)
    try:
        yield hop
    finally:
        hop.close()


@pytest.fixture
def pool(distant):  # noqa: ANN001, ANN201
    """The API's own pool class and settings, through the hop."""

    with TimedConnectionPool(distant.dsn, TRANSACTION.business) as opened:
        yield opened

MIB = 1024 * 1024
#: The step a database round trip or a storage call belongs to: the innermost
#: of these functions on its stack. Steps the code no longer has stay at zero.
STEPS = {
    "assigning": "assign: transaction, sender locks, held file",
    "assignable": "assign: sender's proof for the Business",
    "claim": "assign: Business file",
    "stage": "assign: Business file",
    "record_whatsapp_upload": "assign: upload ledger",
    "assign_messages": "assign: held rows, messages and wake",
    "assign": "assign: Business owner locks",
    "landing": "land: transaction, sender locks, held file",
    "_copy": "land: copy the bytes",
    "publish_capture": "land: copy the bytes",
    "_settle_held_charge": "land: read counter",
    "bind_preparation": "land: bind the read",
    "record_dispatch_preparation": "land: queue the first read",
    "_finish_read": "land: build the record",
    "landed": "land: mark landed",
    "_place": "land: lease and saved reading",
    "_land": "land: Business owner locks and file",
}
OTHER = "outside the steps"


def _step() -> str:
    frame = sys._getframe(2)
    while frame is not None:
        found = STEPS.get(frame.f_code.co_name)
        if found is not None:
            return found
        frame = frame.f_back
    return OTHER


def _boundary() -> str:
    """The transaction boundary a round trip with no statement is."""

    frame = sys._getframe(2)
    while frame is not None:
        name, local = frame.f_code.co_name, frame.f_locals
        if name in ("__enter__", "__exit__") and "transaction" in frame.f_code.co_filename:
            kind = "savepoint" if getattr(local["self"], "savepoint_name", None) else "top"
            return f"<transaction {name.strip('_')} {kind}>"
        frame = frame.f_back
    return "<other>"


class Meter:
    """Counts one assignment's database round trips and storage calls by step."""

    def __init__(self) -> None:
        self.on = False
        self.begin()

    def begin(self) -> None:
        self.steps: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.locked_at: float | None = None
        self.trace: list[str] = []
        self.sent: list[str] = []

    def add(self, step: str, **amounts: float) -> None:
        if self.on:
            for name, amount in amounts.items():
                self.steps[step][name] += amount


class MeteredObjects:
    """The object store, with every call counted and held as a bucket in
    another region holds it."""

    def __init__(
        self, objects: Any, meter: Meter, call_seconds: float, mib_seconds: float
    ) -> None:
        self._objects, self._meter = objects, meter
        self._call, self._mib = call_seconds, mib_seconds
        self.bucket = objects.bucket

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._objects, name)
        if not callable(target) or name.startswith("_"):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            started = perf_counter()
            result = target(*args, **kwargs)
            moved = sum(len(v) for v in (*args, result) if isinstance(v, bytes))
            sleep(self._call + self._mib * moved / MIB)
            self._meter.add(
                _step(),
                storage_calls=1,
                storage_bytes=moved,
                storage_ms=(perf_counter() - started) * 1000,
                **{f"storage_{name}": 1},
            )
            if self._meter.on:
                self._meter.trace.append(f"{_step()} | 0 | <storage {name} {moved} bytes>")
            return result

        return call


@contextmanager
def metered(meter: Meter, hop: CountingDatabase) -> Iterator[None]:
    """Every wait on the database belongs to the step it runs in, with the
    round trips the hop saw during it: none when the statement was held back."""

    wait, execute = psycopg.Connection.wait, psycopg.Cursor.execute

    def noted(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        text = query if isinstance(query, str) else query.as_string(self.connection)
        meter.sent.append(" ".join(text.split())[:200])
        return execute(self, query, *args, **kwargs)

    def timed(self: Any, gen: Any, *args: Any, **kwargs: Any) -> Any:
        started, before = perf_counter(), hop.trips(self)
        try:
            return wait(self, gen, *args, **kwargs)
        finally:
            ended = perf_counter()
            step, trips = _step(), hop.trips(self) - before
            meter.add(step, db_round_trips=trips, db_ms=(ended - started) * 1000)
            if trips:
                sent, meter.sent = meter.sent or [_boundary()], []
                if meter.on:
                    meter.trace.append(f"{step} | {trips} | {' ;; '.join(sent)}")
                if meter.on and meter.locked_at is None and any(
                    "pg_advisory_xact_lock" in statement for statement in sent
                ):
                    meter.locked_at = ended

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Connection, "wait", timed)
        patch.setattr(psycopg.Cursor, "execute", noted)
        yield


def _pdf(size: int) -> bytes:
    fake = Faker("es")
    return b"%PDF-1.4\n" + fake.sentence().encode() + fake.binary(length=size)


def _held_pdf(sender: Any, size: int) -> Any:
    row = adopt.held.upload(sender, content=_pdf(size))
    adopt.inbound(sender, row)
    return row


def _held_photo(sender: Any) -> Any:
    from argus.api.documents import dispatch_preparation
    from argus.domain.owner_scope import PERSONAL

    key = uuid4().bytes * 2

    async def capture() -> None:
        saved = await sender.service.upload(
            user_id=sender.owner,
            content=RECEIPT_PNG + uuid4().bytes,
            media_type="image/png",
            filename="held.png",
            consent=True,
            scope=PERSONAL,
            on_capture=sender.files.capture(
                user_id=sender.owner,
                sender_link_id=sender.sender_link_id,
                provider_message_key=key,
                reason="no_match",
                now=sender.now,
            ),
        )
        await dispatch_preparation(
            sender.service, sender.owner, saved.connection_id, scope=PERSONAL
        )

    asyncio.run(capture())
    row = next(
        r
        for r in sender.files.list_for_user(sender.owner)
        if r.provider_message_key == key
    )
    adopt.inbound(sender, row)
    # The sender's preview is what saves the photo's rebuilt image.
    sender.service.source_bytes(
        user_id=sender.owner, connection_id=row.connection_id, scope=PERSONAL
    )
    return row


def _read(sender: Any, row: Any) -> Any:
    assert adopt.held.read(sender, row) == "prepared"
    return row


def _sibling(sender: Any, row: Any) -> Any:
    again = sender.files.hold(
        user_id=sender.owner,
        sender_link_id=sender.sender_link_id,
        provider_message_key=uuid4().bytes * 2,
        connection_id=row.connection_id,
        reason="no_match",
        now=sender.now,
    )
    adopt.inbound(sender, again)
    return row


def _cases(sender: Any, own: str, size: int) -> dict[str, tuple[Callable[[], Any], str]]:
    client = sender.space
    return {
        "read file, another owner's Business": (
            lambda: _read(sender, _held_pdf(sender, size)),
            client,
        ),
        "read file, sender's own Business": (
            lambda: _read(sender, _held_pdf(sender, size)),
            own,
        ),
        "unread file": (lambda: _held_pdf(sender, size), client),
        "read photo with its rebuilt image": (
            lambda: _read(sender, _held_photo(sender)),
            client,
        ),
        "read file sent twice (two held rows)": (
            lambda: _sibling(sender, _read(sender, _held_pdf(sender, size))),
            client,
        ),
    }


Run = tuple[float, float, dict[str, dict[str, float]]]


def _summary(runs: list[Run]) -> dict:
    names = sorted({name for _, _, steps in runs for name in steps})
    fields = sorted(
        {field for _, _, steps in runs for step in steps.values() for field in step}
    )

    def mid(values: list[float]) -> float:
        return round(median(values), 1)

    steps = {
        name: {
            field: mid([steps.get(name, {}).get(field, 0.0) for _, _, steps in runs])
            for field in fields
            if any(steps.get(name, {}).get(field) for _, _, steps in runs)
        }
        for name in names
    }
    total = {
        field: mid(
            [sum(step.get(field, 0.0) for step in steps.values()) for _, _, steps in runs]
        )
        for field in fields
    }
    return {
        "wall_ms": mid([wall for wall, _, _ in runs]),
        "lock_hold_ms": mid([held for _, held, _ in runs]),
        "total": total,
        "steps": steps,
    }


PHASES = ("assign", "land")


def measure(
    distant: CountingDatabase,
    sender: Any,
    monkeypatch: pytest.MonkeyPatch,
    *,
    runs: int = 1,
    size: int = 4096,
    db_ms: int = 0,
    storage_ms: int = 0,
    mib_ms: int = 0,
) -> dict[str, dict[str, tuple[list[Run], list[str]]]]:
    """Assign and land ``runs`` fresh files of each case and meter each step
    apart: its wall and lock time, what it cost, and the last one's trace."""

    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "1000")
    with sender.pool.connection() as db:
        own = owned_space(db, sender.owner)
    prepare_phone_business(sender.pool, own, sender.owner)
    meter = Meter()
    store = sender.service.store
    plain = store.objects
    slow = MeteredObjects(plain, meter, storage_ms / 1000, mib_ms / 1000)
    found: dict[str, dict[str, tuple[list[Run], list[str]]]] = {}

    def metered_call(call: Callable[[], Any]) -> tuple[Any, Run]:
        meter.begin()
        store.objects, distant.delay, meter.on = slow, db_ms / 1000, True
        started = perf_counter()
        try:
            result = call()
        finally:
            ended = perf_counter()
            store.objects, distant.delay, meter.on = plain, 0.0, False
        assert meter.locked_at is not None
        return result, (
            (ended - started) * 1000,
            (ended - meter.locked_at) * 1000,
            {step: dict(cost) for step, cost in meter.steps.items()},
        )

    with metered(meter, distant):
        for name, (prepare, business) in _cases(sender, own, size).items():
            measured: dict[str, list[Run]] = {phase: [] for phase in PHASES}
            traces: dict[str, list[str]] = {}
            for _ in range(runs):
                row = prepare()
                result, run = metered_call(
                    lambda row=row, business=business: sender.service.adopt(
                        user_id=sender.owner, held_id=row.id, business_id=business
                    )
                )
                assert not result.replayed and result.status == "queued", name
                measured["assign"].append(run)
                traces["assign"] = list(meter.trace)
                landed, run = metered_call(
                    lambda result=result: land(
                        sender.service, sender.owner, result.connection_id
                    )
                )
                assert landed, name
                measured["land"].append(run)
                traces["land"] = list(meter.trace)
            found[name] = {phase: (measured[phase], traces[phase]) for phase in PHASES}
    return found


def spent(run: Run) -> dict[str, int]:
    """What one assignment cost in all: database round trips, storage calls
    by kind, and the bytes those calls moved."""

    total: dict[str, int] = defaultdict(int)
    for step in run[2].values():
        for field, amount in step.items():
            if field == "db_round_trips" or (
                field.startswith("storage_") and field not in ("storage_ms", "storage_calls")
            ):
                total[field] += int(amount)
    return dict(total)


def test_assign_timings(distant, sender, monkeypatch, report_path: Path) -> None:  # noqa: ANN001
    settings = {
        name: int(os.environ[f"WA_ASSIGN_{name.upper()}"])
        for name in ("runs", "size", "db_ms", "storage_ms", "mib_ms")
    }
    report: dict[str, Any] = {**settings, "cases": {}}
    for name, phases in measure(distant, sender, monkeypatch, **settings).items():
        report["cases"][name] = {
            phase: {**_summary(runs), "trace": trace}
            for phase, (runs, trace) in phases.items()
        }
    report_path.write_text(json.dumps(report, indent=1))


class _Report:
    def __init__(self, path: Path) -> None:
        self.path = path

    @pytest.fixture
    def report_path(self) -> Path:
        return self.path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--file-bytes", type=int, default=400_000)
    parser.add_argument("--db-ms", type=int, default=24)
    parser.add_argument("--storage-ms", type=int, default=150)
    parser.add_argument("--mib-ms", type=int, default=40)
    args = parser.parse_args()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    os.environ.update(
        WA_ASSIGN_RUNS=str(args.runs),
        WA_ASSIGN_SIZE=str(args.file_bytes),
        WA_ASSIGN_DB_MS=str(args.db_ms),
        WA_ASSIGN_STORAGE_MS=str(args.storage_ms),
        WA_ASSIGN_MIB_MS=str(args.mib_ms),
    )
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Report(report)],
    )
    if code != 0 or not report.exists():
        raise SystemExit(f"no timing report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
