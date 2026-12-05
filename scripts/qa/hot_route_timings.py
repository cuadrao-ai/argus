"""Median milliseconds, statements and Business lock time per hot Business
route, with ``--delay-ms`` (10 by default) added to each database round trip,
alone and inside a page reload burst, written as JSON. It seeds the Business
that ``tests/test_business_request_statements_postgres.py`` counts statements
on. ``--production`` runs it under production's Business switches.

Needs a throwaway local Supabase exported as ``ARGUS_DISPOSABLE_DATABASE_URL``
and ``ARGUS_LOCAL_SUPABASE_*``:

    poetry run python -m scripts.qa.hot_route_timings temp/hot-route-timings.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from threading import Thread
from time import perf_counter
from urllib.parse import urlsplit, urlunsplit

import pytest

from tests import test_business_request_statements_postgres as statements
from tests import test_financial_accounts_postgres as shared
from tests.business_accept_support import accepting
from tests.business_list_mix import KINDS, MONTH, seed
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.test_business_request_statements_postgres import (
    access_lines,
    dossier,
    first_of_each_kind,
    upload,
    written,
)
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig

#: What a page reload asks for at once, as the web sends it.
RELOAD = (
    ("/business/receipts", {"view": "inbox"}),
    ("/business/receipts", {"view": "all"}),
    ("/business/overview", MONTH),
    ("/business/workspace", {}),
    ("/business/setup", {}),
    ("/business/spaces", {}),
    ("/business/captures", {}),
)


class DistantDatabase:
    """A TCP hop in front of Postgres that holds each answer ``delay`` seconds,
    as a database in another region does, for every round trip alike."""

    def __init__(self, dsn: str) -> None:
        self.target = urlsplit(dsn)
        self.delay = 0.0
        self.loop = asyncio.new_event_loop()
        Thread(target=self.loop.run_forever, daemon=True).start()
        self.server = asyncio.run_coroutine_threadsafe(
            asyncio.start_server(self._connect, "127.0.0.1", 0), self.loop
        ).result()
        port = self.server.sockets[0].getsockname()[1]
        self.dsn = urlunsplit(self.target._replace(netloc=self.target.netloc.replace(
            f"{self.target.hostname}:{self.target.port}", f"127.0.0.1:{port}"
        )))

    async def _connect(self, client_reader, client_writer) -> None:  # noqa: ANN001
        server_reader, server_writer = await asyncio.open_connection(
            self.target.hostname, self.target.port
        )
        await asyncio.gather(
            self._pipe(client_reader, server_writer, held=False),
            self._pipe(server_reader, client_writer, held=True),
            return_exceptions=True,
        )

    async def _pipe(self, reader, writer, *, held: bool) -> None:  # noqa: ANN001
        queue: asyncio.Queue = asyncio.Queue()

        async def deliver() -> None:
            while (item := await queue.get()) is not None:
                due, data = item
                await asyncio.sleep(max(0.0, due - self.loop.time()))
                writer.write(data)
                await writer.drain()
            writer.close()

        delivering = asyncio.create_task(deliver())
        try:
            while data := await reader.read(65536):
                await queue.put((self.loop.time() + (self.delay if held else 0.0), data))
        finally:
            await queue.put(None)
            await delivering

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.server.close)
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture
def distant(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """The app and its seeds reach Postgres through a ``DistantDatabase``."""

    hop = DistantDatabase(shared.DSN)
    monkeypatch.setattr(shared, "DSN", hop.dsn)
    monkeypatch.setenv("ARGUS_DISPOSABLE_DATABASE_URL", hop.dsn)
    try:
        yield hop
    finally:
        hop.close()


@contextmanager
def lock_timing():
    """Each access line also names the time its request spent taking the
    Business lock (``lock_ms``) and how often it took it (``locks``)."""

    from argus.api import request_access
    from argus.domain import db_timing
    from argus.domain.business import transactions

    lock = transactions.lock_owner
    line = request_access.access_line

    def timed_lock(connection, owner_id: str, **kwargs) -> None:  # noqa: ANN001, ANN003
        started = perf_counter()
        try:
            lock(connection, owner_id, **kwargs)
        finally:
            timings = db_timing._current.get()
            if timings is not None:
                timings.add("lock", started, perf_counter())
                timings.steps["locks"] = timings.steps.get("locks", 0) + 1

    def with_lock(method, route, status, duration_ms, timings):  # noqa: ANN001, ANN202
        return line(method, route, status, duration_ms, timings) + (
            f" lock_ms={int(timings.steps.get('lock', 0.0))}"
            f" locks={int(timings.steps.get('locks', 0))}"
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(transactions, "lock_owner", timed_lock)
        patch.setattr(request_access, "access_line", with_lock)
        yield


def numbers(found: list[str], delay_ms: int) -> dict:
    rows = [
        (
            int(re.search(r"db_queries=(\d+)", line).group(1)),
            int(re.search(r"duration_ms=(\d+)", line).group(1)),
            int(m.group(1)) if (m := re.search(r"lock_ms=(\d+)", line)) else 0,
            int(m.group(1)) if (m := re.search(r"locks=(\d+)", line)) else 0,
        )
        for line in found
    ]
    return {
        "n": len(rows),
        "statements": median(row[0] for row in rows),
        "median_ms": median(row[1] for row in rows),
        "median_db_wait_ms": median(
            int(re.search(r"db_wait_ms=(\d+)", line).group(1)) if "db_wait_ms" in line else 0
            for line in found
        ),
        "median_lock_ms": median(row[2] for row in rows),
        # Time in the lock statement past its own round trip: waiting
        # for another transaction of the same Business.
        "median_lock_wait_ms": median(max(0, row[2] - delay_ms * row[3]) for row in rows),
        "locks": median(row[3] for row in rows),
    }


def test_hot_route_timings(  # noqa: ANN001
    distant, request, report_path: Path, delay_ms: int, production: bool
) -> None:
    rig = request.getfixturevalue("production_rig" if production else "rig")
    kinds = seed(rig, rig.alice, 3 * len(KINDS), workers=3)
    by_kind = first_of_each_kind(kinds)
    owner = rig.alice.headers
    lines: dict[str, list[str]] = {}

    def timed(route: str, method: str, path: str, **kwargs) -> dict:  # noqa: ANN003
        with access_lines() as found:
            answer = rig.client.request(method, f"{API}{path}", **kwargs)
        assert answer.status_code == 200, (route, answer.text)
        lines.setdefault(route, []).extend(found)
        return answer.json()

    distant.delay = delay_ms / 1000
    with lock_timing():
        opened = [ids[0] for ids in by_kind.values()][:7]
        for receipt_id in opened:
            body = timed("detail", "GET", f"/business/receipts/{receipt_id}", headers=owner)
            timed(
                "mark_seen",
                "POST",
                f"/business/receipts/{receipt_id}/read",
                json={"completion_cursor": body["activity"]["completion_cursor"] or "0" * 64},
                headers=owner,
            )
            timed("list", "GET", "/business/receipts", params={"view": "inbox"}, headers=owner)
            timed("overview", "GET", "/business/overview", params=MONTH, headers=owner)
        targets = [*by_kind["purchase"], *by_kind["usd"], *by_kind["credit_note"]]
        for index, receipt_id in enumerate(targets[:5]):
            found = dossier(rig, receipt_id)
            timed(
                "review",
                "PATCH",
                f"/business/drafts/{found['draft_id']}/review",
                json={
                    "version": found["version"],
                    "facts": {"counterparty": {"state": "known", "value": f"REVISADA {index}"}},
                },
                headers=written(rig),
            )
            found = dossier(rig, receipt_id)
            route = "approve" if index % 2 == 0 else "delete"
            timed(
                route,
                "POST",
                f"/business/drafts/{found['draft_id']}/{route}",
                **(
                    {"json": accepting(found, found["approval_action"])}
                    if route == "approve"
                    else {}
                ),
                headers=written(rig),
            )
        for index in range(5):
            sent = upload(rig, 950 + index)
            lines.setdefault("upload", []).append(
                f"status=200 duration_ms={sent.duration_ms} x db_queries={sent.statements}"
            )
        burst: list[str] = []
        with ThreadPoolExecutor(len(RELOAD)) as pool:
            for _ in range(5):
                with access_lines() as found:
                    list(
                        pool.map(
                            lambda read: rig.client.get(
                                f"{API}{read[0]}", params=read[1], headers=owner
                            ),
                            RELOAD,
                        )
                    )
                burst.extend(found)

    report = {route: numbers(found, delay_ms) for route, found in lines.items()}
    report["reload_burst"] = numbers(burst, delay_ms)
    for read in sorted({re.search(r"route=(\S+)", line).group(1) for line in burst}):
        report[f"burst {read}"] = numbers(
            [line for line in burst if f"route={read} " in line], delay_ms
        )
    report_path.write_text(json.dumps(report, indent=1))


class _Report:
    """Hands the report path, the delay and the switches to the run as fixtures."""

    def __init__(self, path: Path, delay_ms: int, production: bool) -> None:
        self.path = path
        self.delay = delay_ms
        self.switches = production

    @pytest.fixture
    def report_path(self) -> Path:
        return self.path

    @pytest.fixture
    def delay_ms(self) -> int:
        return self.delay

    @pytest.fixture
    def production(self) -> bool:
        return self.switches


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="where the JSON report is written")
    parser.add_argument("--delay-ms", type=int, default=10)
    parser.add_argument(
        "--production",
        action="store_true",
        help="run under the switches of tests.business_production_switches",
    )
    args = parser.parse_args()
    report = args.report.resolve()
    report.unlink(missing_ok=True)
    # tests/conftest.py holds the suite's autouse fixtures (provider-free env,
    # mock auth); this file sits outside tests/, so pytest would not load it.
    code = pytest.main(
        [__file__, "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Report(report, args.delay_ms, args.production)],
    )
    if code != 0 or not report.exists():
        raise SystemExit(f"no timing report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
