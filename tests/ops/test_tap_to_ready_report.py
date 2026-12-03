"""The tap-to-ready report reads ``render logs -o json`` and says where each
document's time went (#2633). Its ready lines are written by the worker's own
``log_ready``, so the report and the log agree on one format."""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from argus.domain.ingestion.documents.read_log import ReadTimes, log_ready
from faker import Faker
from loguru import logger

from scripts.ops import tap_to_ready_report as tap

fake = Faker()
START = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)
# The default sink's prefix, as the host keeps it in the message.
FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} - {message}"


def _render(at: datetime, message: str) -> dict:
    return {
        "id": fake.uuid4(),
        "timestamp": at.isoformat().replace("+00:00", "Z"),
        "labels": [{"name": "level", "value": "info"}],
        "message": message,
    }


def _ready(
    connection: str,
    saved: datetime,
    gaps: tuple[int, int, int, int],
    code: str | None = None,
) -> dict:
    moments = [saved]
    for gap in gaps:
        moments.append(moments[-1] + timedelta(milliseconds=gap))
    written: list[str] = []
    sink = logger.add(written.append, format=FORMAT)
    try:
        log_ready(connection, ReadTimes(*moments[:4]), moments[4], attempt=1, code=code)
    finally:
        logger.remove(sink)
    return _render(moments[4], written[0].rstrip("\n"))


def _saved(connection: str, at: datetime, *, duplicate: bool) -> dict:
    return _render(
        at,
        f"2026-12-03 14:00:00.000 | INFO     | argus.api.request_access:__call__:99 - "
        f"document_saved connection_id={connection} duplicate={duplicate} queued={not duplicate} "
        "status=200 duration_ms=2500 auth_ms=40 db_wait_ms=1200 db_connect_ms=0 "
        "db_query_ms=900 db_queries=88",
    )


@pytest.fixture
def batch() -> list[dict]:
    """Three new uploads and one duplicate of the first, with a request line
    between them that is not a document line. Two reads end; one fails."""
    first, second, third = (fake.uuid4() for _ in range(3))
    at = [START + timedelta(seconds=seconds) for seconds in range(4)]
    return [
        _saved(first, at[0], duplicate=False),
        _render(at[0], "request method=GET route=/api/v1/business/overview status=200"),
        _saved(second, at[1], duplicate=False),
        _saved(first, at[2], duplicate=True),
        _saved(third, at[3], duplicate=False),
        _ready(first, at[0], (100, 400, 5000, 500)),
        _ready(second, at[1], (3000, 600, 7000, 1400), code="extraction_provider_failed"),
    ]


def test_the_report_counts_uploads_and_ranks_each_gap(batch: list[dict]) -> None:
    assert tap.report(batch).splitlines() == [
        "uploads 4: new 3, duplicate 1",
        "ready 2: read 1, failed 1, extraction_provider_failed 1",
        "waiting 1: new uploads with a queued read and no ready line",
        "batch 13.0 s: first document_saved to last document_ready",
        "",
        "gap_ms                          p50      p95      max     n",
        "saved_to_pulled                 100     3000     3000     2",
        "pulled_to_provider_start        400      600      600     2",
        "provider_ms                    5000     7000     7000     2",
        "provider_end_to_ready           500     1400     1400     2",
        "saved_to_ready                 6000    12000    12000     2",
    ]


@pytest.mark.parametrize(
    "dump",
    [
        pytest.param(lambda logged: "".join(json.dumps(e, indent=2) for e in logged), id="concatenated"),
        pytest.param(lambda logged: "\n".join(json.dumps(e) for e in logged), id="one per line"),
        pytest.param(json.dumps, id="array"),
    ],
)
def test_the_report_reads_what_render_logs_prints(
    batch: list[dict], dump, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:  # noqa: ANN001
    monkeypatch.setattr("sys.stdin", io.StringIO(dump(batch)))

    tap.main()

    assert capsys.readouterr().out == tap.report(batch)


def test_a_read_with_no_provider_call_counts_only_its_total() -> None:
    connection = fake.uuid4()
    written: list[str] = []
    sink = logger.add(written.append, format=FORMAT)
    try:
        log_ready(
            connection,
            ReadTimes(START),
            START + timedelta(hours=6),
            attempt=1,
            code="read_deadline_passed",
        )
    finally:
        logger.remove(sink)

    shown = tap.report([_render(START + timedelta(hours=6), written[0])]).splitlines()

    assert shown[1] == "ready 1: read 0, failed 1, read_deadline_passed 1"
    assert shown[3] == "batch n/a: first document_saved to last document_ready"
    assert shown[6] == f"{'saved_to_pulled':<26}{'-':>9}{'-':>9}{'-':>9}{0:>6}"
    assert shown[-1] == f"{'saved_to_ready':<26}{21600000:>9}{21600000:>9}{21600000:>9}{1:>6}"
