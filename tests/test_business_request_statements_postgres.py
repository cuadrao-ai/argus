"""Over HTTP, on the real app, Auth and Postgres: the hottest Business routes
send at most a fixed number of statements, counted by the counter the access
log reports as ``db_queries``, and answer with the same fields and values as
before, on a Business of 45 receipts in every state the Bandeja knows."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from typing import Any, NamedTuple
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest
from loguru import logger

from tests import business_list_mix
from tests import test_business_list_reads_postgres as list_reads
from tests import test_financial_accounts_postgres as shared
from tests.business_accept_support import accepting
from tests.business_list_mix import KINDS, MONTH, _read, seed
from tests.test_business_reading_setting_postgres import _upload as mix_upload
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = list_reads.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig

#: The most statements each route may send on the seeded Business. Before
#: they were cut: detail 77, list 86, overview 103, mark_seen 101, review 69,
#: approve 247, delete 117, upload 90.
CEILINGS = {
    "detail": 41,
    "list": 49,
    "overview": 62,
    "mark_seen": 42,
    "review": 65,
    "approve": 202,
    "delete": 78,
    "upload": 63,
}
_ACCESS = re.compile(r"status=(\d+) duration_ms=(\d+) .* db_queries=(\d+)")


class Sent(NamedTuple):
    status: int
    body: Any
    statements: int
    duration_ms: int


@contextmanager
def access_lines():
    """The access lines the app logs meanwhile, one per request."""

    lines: list[str] = []
    sink = logger.add(
        lines.append,
        filter=lambda record: record["message"].startswith("request method="),
        format="{message}",
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


def counted(line: str) -> tuple[int, int]:
    found = _ACCESS.search(line)
    assert found, line
    return int(found.group(3)), int(found.group(2))


def send(rig, method: str, path: str, **kwargs) -> Sent:  # noqa: ANN001, ANN003
    with access_lines() as lines:
        answer = rig.client.request(method, f"{API}{path}", **kwargs)
    [line] = lines
    statements, duration = counted(line)
    body = answer.json() if answer.content else None
    return Sent(answer.status_code, body, statements, duration)


def written(rig) -> dict:  # noqa: ANN001
    return {**rig.alice.headers, "Idempotency-Key": str(uuid4())}


def dossier(rig, receipt_id: str) -> dict:  # noqa: ANN001
    detail = send(rig, "GET", f"/business/receipts/{receipt_id}", headers=rig.alice.headers)
    found = send(
        rig, "GET", f"/business/drafts/{detail.body['draft_id']}/dossier", headers=rig.alice.headers
    )
    assert found.status == 200, found.body
    return found.body


def upload(rig, index: int) -> Sent:  # noqa: ANN001
    """One more receipt through the product upload, read by the stub."""

    answers = []

    def kept(world, content: bytes):  # noqa: ANN001, ANN202
        answers.append(mix_upload(world, content))
        return answers[-1]

    with access_lines() as lines, pytest.MonkeyPatch.context() as patch:
        patch.setattr(business_list_mix, "_upload", kept)
        _read(rig, rig.alice, index, lambda i, d: {})
    [line] = [line for line in lines if "method=POST route=/api/v1/business/receipts " in line]
    statements, duration = counted(line)
    [answer] = answers
    return Sent(answer.status_code, answer.json(), statements, duration)


def first_of_each_kind(kinds: dict[str, str]) -> dict[str, list[str]]:
    by_kind: dict[str, list[str]] = {}
    for receipt_id, kind in kinds.items():
        by_kind.setdefault(kind, []).append(receipt_id)
    return by_kind


DETAIL_FIELDS = (
    "title",
    "status",
    "attention",
    "error_code",
    "read_pending",
    "preparable",
    "enterable",
    "document_type",
    "document_type_editable",
    "personal_editable",
    "delete_available",
    "restore_available",
    "merchant",
    "occurred_on",
    "amount",
    "currency",
    "fiscal_known",
    "fiscal_value",
    "missing_fields",
    "channel",
    "email_original",
    "version",
    "due_on",
    "preview_media_type",
    "replayed",
    "bandeja",
)


def detail_facts(body: dict) -> dict:
    group = body["bandeja_group"]
    return {
        **{field: body.get(field) for field in DETAIL_FIELDS},
        "group": (group["group"], group["reason"], group["label"], group["version"]),
        "group_names_its_draft": group["draft_id"] == body["draft_id"],
        "activity": (body["activity"]["state"], body["activity"]["unread"]),
        "deleted": bool(body["deleted"]),
        "has_expense": bool(body["expense_id"]),
        "capabilities": sorted(body["record_context"]["capabilities"]),
        "space_name": body["record_context"]["space_name"].startswith("Negocio de "),
        "evidence_total": (body["evidence"] or {}).get("total"),
        "sent_by": body["sent_by"]["kind"],
    }


def row_facts(rows: list[dict], kind_of: dict[str, str]) -> list[tuple]:
    return sorted(
        (
            kind_of.get(row["id"], "new"),
            row["status"],
            row["bandeja_group"]["group"],
            row["bandeja_group"]["reason"],
            row["activity"]["state"],
            row["activity"]["unread"],
            row["delete_available"],
            row["restore_available"],
        )
        for row in rows
    )


def dossier_facts(body: dict) -> dict:
    group = body["bandeja_group"]
    return {
        "version": body["version"],
        "title": body["title"],
        "counterparty": (
            body["facts"]["counterparty"]["state"],
            body["facts"]["counterparty"].get("value"),
            body["facts"]["counterparty"].get("origin"),
        ),
        "group": (group["group"], group["reason"]),
        "listo_gaps": body["listo_gaps"],
        "approval": (
            (body.get("approval_result") or {}).get("status"),
            (body.get("approval_result") or {}).get("reviewed_version"),
        ),
        "delete_available": body.get("delete_available"),
        "restore_available": body.get("restore_available"),
    }


def walk(rig) -> tuple[dict, Counter]:  # noqa: ANN001
    """The hot routes on one seeded Business, in the order a person meets
    them: each answer's facts, and the most statements each route sent."""

    kinds = seed(rig, rig.alice, 3 * len(KINDS), workers=3)
    by_kind = first_of_each_kind(kinds)
    kind_of = {receipt_id: f"{kind}{n}" for kind, ids in by_kind.items() for n, receipt_id in enumerate(ids)}
    owner = rig.alice.headers
    most: Counter = Counter()
    facts: dict[str, Any] = {}

    def note(route: str, sent: Sent, status: int = 200) -> Any:
        assert sent.status == status, (route, sent.body)
        most[route] = max(most[route], sent.statements)
        return sent.body

    cursors = {}
    facts["detail"] = {}
    for kind, ids in by_kind.items():
        body = note("detail", send(rig, "GET", f"/business/receipts/{ids[0]}", headers=owner))
        facts["detail"][kind] = detail_facts(body)
        cursors[kind] = body["activity"]["completion_cursor"]
    for view in ("inbox", "all"):
        body = note("list", send(rig, "GET", "/business/receipts", params={"view": view}, headers=owner))
        facts[f"list_{view}"] = {"counts": body["activity"], "rows": row_facts(body["items"], kind_of)}
    body = note("overview", send(rig, "GET", "/business/overview", params=MONTH, headers=owner))
    facts["overview"] = {
        field: body[field]
        for field in (
            "totals",
            "fiscal_totals",
            "without_fiscal_totals",
            "ready_to_review_count",
            "bandeja_listo_count",
            "bandeja_attention_count",
            "por_igualar_count",
            "outside_period_count",
            "outside_period_latest_on",
        )
    }
    facts["mark_seen"] = {}
    for kind, ids in by_kind.items():
        body = note(
            "mark_seen",
            send(
                rig,
                "POST",
                f"/business/receipts/{ids[0]}/read",
                json={"completion_cursor": cursors[kind] or "0" * 64},
                headers=owner,
            ),
        )
        facts["mark_seen"][kind] = (
            body["state"],
            body["unread"],
            body["completion_cursor"] == cursors[kind],
        )
    body = note("list", send(rig, "GET", "/business/receipts", params={"view": "all"}, headers=owner))
    facts["list_after_seen"] = body["activity"]

    reviewed = dossier(rig, by_kind["purchase"][1])
    body = note(
        "review",
        send(
            rig,
            "PATCH",
            f"/business/drafts/{reviewed['draft_id']}/review",
            json={
                "version": reviewed["version"],
                "facts": {"counterparty": {"state": "known", "value": "FERRETERIA REVISADA"}},
            },
            headers=written(rig),
        ),
    )
    facts["review"] = dossier_facts(body)
    approved = dossier(rig, by_kind["usd"][1])
    body = note(
        "approve",
        send(
            rig,
            "POST",
            f"/business/drafts/{approved['draft_id']}/approve",
            json=accepting(approved, approved["approval_action"]),
            headers=written(rig),
        ),
    )
    facts["approve"] = {**dossier_facts(body), "inbox_counts": body["inbox_counts"]}
    deleted = dossier(rig, by_kind["purchase"][2])
    body = note(
        "delete",
        send(rig, "POST", f"/business/drafts/{deleted['draft_id']}/delete", headers=written(rig)),
    )
    facts["delete"] = {
        "deleted": body["deleted"],
        "inbox_counts": body["inbox_counts"],
        "purge_at": body.get("purge_at") is not None,
        "registros_count": body.get("registros_count"),
    }
    body = note("upload", upload(rig, 900))
    facts["upload"] = {
        **{field: body.get(field) for field in DETAIL_FIELDS},
        "group": (body["bandeja_group"]["group"], body["bandeja_group"]["reason"]),
        "activity": (body["activity"]["state"], body["activity"]["unread"]),
    }
    return facts, most


#: The facts every route answered with before its statements were cut, on
#: this seeded Business. Rewrite them only for a change of answer that is
#: meant: ``CUADRAO_CAPTURE_HOT_ROUTE_FACTS=1`` writes what the routes answer now.
FACTS = Path(__file__).parent / "business" / "fixtures" / "hot_route_facts.json"


def test_hot_routes_answer_as_before_within_their_statement_ceilings(rig) -> None:  # noqa: ANN001
    facts, most = walk(rig)
    found = json.loads(json.dumps(facts))
    if os.getenv("CUADRAO_CAPTURE_HOT_ROUTE_FACTS"):
        FACTS.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
    expected = json.loads(FACTS.read_text())
    for route in expected:
        assert found[route] == expected[route], route
    assert set(found) == set(expected)
    assert {route: most[route] for route in CEILINGS} == {
        route: min(most[route], ceiling) for route, ceiling in CEILINGS.items()
    }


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

    from time import perf_counter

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


@pytest.mark.skipif(
    not os.getenv("CUADRAO_HOT_ROUTE_TIMINGS"), reason="a timing run writes a report"
)
def test_hot_route_timings(distant, rig) -> None:  # noqa: ANN001
    """Median milliseconds and lock time per hot route with 10 ms added to
    each database round trip, alone and inside a reload burst; written as
    JSON to the path ``CUADRAO_HOT_ROUTE_TIMINGS`` names."""

    from concurrent.futures import ThreadPoolExecutor
    from statistics import median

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

    distant.delay = 0.010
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

    def numbers(found: list[str]) -> dict:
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
            "median_lock_wait_ms": median(max(0, row[2] - 10 * row[3]) for row in rows),
            "locks": median(row[3] for row in rows),
        }

    report = {route: numbers(found) for route, found in lines.items()}
    report["reload_burst"] = numbers(burst)
    for read in sorted({re.search(r"route=(\S+)", line).group(1) for line in burst}):
        report[f"burst {read}"] = numbers([line for line in burst if f"route={read} " in line])
    Path(os.environ["CUADRAO_HOT_ROUTE_TIMINGS"]).write_text(json.dumps(report, indent=1))
