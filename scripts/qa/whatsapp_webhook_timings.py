"""Measure signed webhook acknowledgement on disposable Postgres.

Run the same harness against the base and head checkouts, with no worker
running. The in-process HTTP client invokes the real router. The Postgres
wire hop adds latency to each response; only the media endpoints are faked.

    poetry run python -m scripts.qa.whatsapp_webhook_timings temp/webhook.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from base64 import urlsafe_b64encode
from contextlib import nullcontext
from copy import copy
from datetime import datetime, timezone
from io import BytesIO
from math import ceil
from pathlib import Path
from signal import SIGTERM
from statistics import median
from time import perf_counter, sleep
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from argus.api import whatsapp
from argus.domain.ingestion.documents import worker as worker_module
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.secrets import KEY_ENV
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from PIL import Image

from tests import test_financial_accounts_postgres as database
from tests import test_whatsapp_webhook_postgres as signed
from tests.ingestion.whatsapp_cases import image
from tests.ingestion.whatsapp_link_support import NOTICE
from tests.ingestion.whatsapp_support import FakeGraph, Media, encode, fixture
from tests.round_trip_support import CountingDatabase, round_trips
from workflows import document_worker

actions = signed.actions
reads_finish_inside_the_request = signed.reads_finish_inside_the_request
users = signed.users
webhook = signed.webhook
pytestmark = signed.pytestmark
__all__ = ["actions", "reads_finish_inside_the_request", "users", "webhook"]

CASES = {"one-file": 1, "ten-files": 10, "statuses": 0, "text": 0, "link-code": 0}


def _png() -> bytes:
    output = BytesIO()
    unique = uuid4().bytes
    image_file = Image.new("RGB", (192, 192), tuple(unique[:3]))
    for x, b in enumerate(unique):
        image_file.putpixel((x, 0), (b, b, b))
    image_file.save(output, format="PNG")
    return output.getvalue()


def _body(case: str, webhook: signed.Webhook) -> bytes:
    count = CASES[case]
    if count:
        messages = []
        for _ in range(count):
            media_id = str(uuid4().int % 10**17)
            message_id = f"wamid.{uuid4().hex}"
            webhook.graph.media[media_id] = Media(_png(), "image/png")
            one = image(media_id, message_id)
            messages.extend(one["entry"][0]["changes"][0]["value"]["messages"])
        value = one["entry"][0]["changes"][0]["value"]
        value["messages"] = messages
        return encode(one, webhook.clock.now)
    if case == "link-code":
        runtime = whatsapp.whatsapp_runtime()
        assert runtime is not None
        issued = runtime.intake.issue_code(
            destination_owner_id=webhook.owner, reply_language="es-419", disclosure=NOTICE
        )
        return encode(
            fixture(
                "text_link_code.json",
                id=f"wamid.{uuid4().hex}",
                sender=f"1555{uuid4().int % 10**7:07d}",
                text=f"CUADRAO {issued.code}",
            ),
            webhook.clock.now,
        )
    name = "status_delivered.json" if case == "statuses" else "text_message.json"
    return encode(fixture(name, id=f"wamid.{uuid4().hex}"), webhook.clock.now)


def _summary(samples: list[tuple[float, int, int]]) -> dict[str, float | int]:
    latency = sorted(ms for ms, _, _ in samples)
    trips = [count for _, count, _ in samples]
    return {
        "runs": len(samples),
        "median_ms": round(median(latency), 2),
        "p95_ms": round(latency[ceil(len(latency) * 0.95) - 1], 2),
        "median_round_trips": median(trips),
        "max_round_trips": max(trips),
        "max_media_calls": max(calls for _, _, calls in samples),
    }


@pytest.fixture(autouse=True)
def hop(monkeypatch: pytest.MonkeyPatch) -> Any:
    target = urlsplit(database.DSN)
    if target.hostname not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("the timing harness requires a disposable local database")
    hop = CountingDatabase(database.DSN)
    monkeypatch.setattr(database, "DSN", hop.dsn)
    try:
        yield hop
    finally:
        hop.close()


@pytest.mark.asyncio
async def test_webhook_timings(
    hop: CountingDatabase,
    webhook: signed.Webhook,
    monkeypatch: pytest.MonkeyPatch,
    timing_options: argparse.Namespace,
) -> None:
    fake = FakeGraph.handler

    def delayed(graph: FakeGraph, request: httpx.Request) -> httpx.Response:
        sleep(timing_options.media_ms / 1000)
        return fake(graph, request)

    monkeypatch.setattr(FakeGraph, "handler", delayed)
    measurements: dict[str, dict[str, Any]] = {}
    hop.delay = timing_options.db_ms / 1000
    try:
        for case in timing_options.cases:
            warm = await webhook.post(_body(case, webhook))
            assert warm.status_code == 200, warm.text
            samples = []
            for _ in range(timing_options.runs):
                body = _body(case, webhook)
                before = sum(hop.round_trips.values())
                media_before = len(webhook.graph.requests)
                started = perf_counter()
                with (
                    round_trips(hop) if timing_options.trace else nullcontext(())
                ) as trace:
                    response = await webhook.post(body)
                elapsed = (perf_counter() - started) * 1000
                trips = sum(hop.round_trips.values()) - before
                assert response.status_code == 200, response.text
                if case == "link-code":
                    result = webhook.store.destination_link(
                        destination_owner_id=webhook.owner
                    )
                    number = json.loads(body)["entry"][0]["changes"][0]["value"][
                        "messages"
                    ][0]["from"]
                    assert result is not None and result.last4 == number[-4:]
                samples.append(
                    (elapsed, trips, len(webhook.graph.requests) - media_before)
                )
            measurements[case] = {**_summary(samples), "samples": samples}
            if timing_options.trace:
                measurements[case]["last_trace"] = [
                    {"site": trip.site, "statement": trip.sent[:150]} for trip in trace
                ]
            timing_options.report.write_text(
                json.dumps(
                    {
                        "db_ms": timing_options.db_ms,
                        "media_ms_per_get": timing_options.media_ms,
                        "cases": measurements,
                    },
                    indent=2,
                )
                + "\n"
            )
    finally:
        hop.delay = 0


@pytest.mark.asyncio
async def test_webhook_phases(
    hop: CountingDatabase,
    webhook: signed.Webhook,
    monkeypatch: pytest.MonkeyPatch,
    timing_options: argparse.Namespace,
) -> None:
    loop = asyncio.get_running_loop()
    send = httpx.AsyncClient.send
    settle = PostgresWhatsAppStore.settle
    read = worker_module.DocumentWorker._read
    nap = worker_module.DocumentWorker._nap

    async def local_only(
        client: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        if client is webhook.client:
            return await send(client, request, **kwargs)
        if request.method == "GET":
            await asyncio.sleep(timing_options.media_ms / 1000)
            return webhook.graph.handler(request)
        assert request.method == "POST" and request.url.path.endswith("/messages")
        return httpx.Response(200, json={"messages": [{"id": "wamid.FAKE-ACK"}]})

    async def attempt() -> dict[str, float]:
        idle, reading = asyncio.Event(), asyncio.Event()
        stops = {}
        phases: dict[str, float] = {}

        def settled(store: PostgresWhatsAppStore, **kwargs: Any) -> Any:
            outcome = settle(store, **kwargs)
            if outcome is not None and outcome.status == "captured":
                phases["capture_settled_ms"] = (perf_counter() - phases["started"]) * 1000
            return outcome

        async def started(
            worker: worker_module.DocumentWorker, connection_id: str, attempt_id: str
        ) -> str:
            phases["read_started_ms"] = (perf_counter() - phases["started"]) * 1000
            reading.set()
            return await read(worker, connection_id, attempt_id)

        async def idle_nap(
            worker: worker_module.DocumentWorker, stop: asyncio.Event, seconds: float
        ) -> bool:
            idle.set()
            return await nap(worker, stop, seconds)

        with monkeypatch.context() as patch:
            patch.setattr(
                loop, "add_signal_handler", lambda signum, fn: stops.update({signum: fn})
            )
            patch.setattr(httpx.AsyncClient, "send", local_only)
            patch.setattr(PostgresWhatsAppStore, "settle", settled)
            patch.setattr(worker_module.DocumentWorker, "_read", started)
            patch.setattr(worker_module.DocumentWorker, "_nap", idle_nap)
            patch.setattr(worker_module, "POLL_SECONDS", timing_options.poll_seconds)
            patch.setattr(document_worker, "require_database_url", lambda: hop.dsn)
            patch.setattr(document_worker, "document_listener_url", lambda dsn: dsn)
            patch.setattr(
                document_worker,
                "storage_source_objects",
                lambda: webhook.documents.store.objects,
            )
            worker_service = copy(webhook.documents)
            worker_service.hub = copy(webhook.documents.hub)
            worker_service.hub.box = None
            patch.setenv(KEY_ENV, urlsafe_b64encode(b"w" * 32).decode("ascii"))
            patch.setattr(
                document_worker,
                "postgres_documents_service",
                lambda *_: worker_service,
            )
            patch.setattr(
                document_worker,
                "load_document_job_settings",
                lambda: DocumentJobSettings(
                    idle_poll_seconds=timing_options.poll_seconds
                ),
            )
            worker = asyncio.create_task(document_worker.serve())
            try:
                await asyncio.wait_for(idle.wait(), 10)
                # Send after startup's LISTEN and owed-work pass have had time to run.
                await asyncio.sleep(0.35)
                webhook.clock.now = datetime.now(timezone.utc)
                body = _body("one-file", webhook)
                phases["started"] = perf_counter()
                response = await webhook.post(body)
                phases["webhook_200_ms"] = (perf_counter() - phases["started"]) * 1000
                assert response.status_code == 200, response.text
                await asyncio.wait_for(reading.wait(), timing_options.poll_seconds + 15)
            finally:
                stops[SIGTERM]()
                await asyncio.wait_for(worker, 15)
        phases.pop("started")
        assert "capture_settled_ms" in phases
        return phases

    hop.delay = timing_options.db_ms / 1000
    try:
        reports = [await attempt() for _ in range(timing_options.runs)]
    finally:
        hop.delay = 0
    timing_options.report.write_text(
        json.dumps(
            {
                "db_ms": timing_options.db_ms,
                "media_ms_per_get": timing_options.media_ms,
                "fixed_idle_poll_seconds": timing_options.poll_seconds,
                "median": {
                    key: round(median(sample[key] for sample in reports), 2)
                    for key in reports[0]
                },
                "samples": reports,
            },
            indent=2,
        )
        + "\n"
    )


class _Benchmark:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args

    @pytest.fixture
    def timing_options(self) -> argparse.Namespace:
        return self.args


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument(
        "--trace", action="store_true", help="include the last request wire trace"
    )
    parser.add_argument("--db-ms", type=int, default=14)
    parser.add_argument(
        "--media-ms", type=int, default=20, help="fixed delay per media GET"
    )
    parser.add_argument("--runs", type=int, default=50)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument(
        "--phases", action="store_true", help="time the real worker and webhook"
    )
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    args = parser.parse_args()
    args.report = args.report.resolve()
    args.report.unlink(missing_ok=True)
    test = "test_webhook_phases" if args.phases else "test_webhook_timings"
    code = pytest.main(
        [f"{__file__}::{test}", "-p", "tests.conftest", "-q", "--no-cov", "-rs"],
        plugins=[_Benchmark(args)],
    )
    if code != 0 or not args.report.exists():
        raise SystemExit(f"no timing report written (pytest exit code {int(code)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
