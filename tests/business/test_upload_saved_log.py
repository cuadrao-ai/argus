"""Each upload logs one ``document_saved`` line with the id its read lines
carry, whether the bytes were new or already saved, and the same time split
as its request line, so duplicates can be counted from the logs (#2633)."""

from __future__ import annotations

import re

import pytest
from loguru import logger

from tests.business.test_business_api import Owner, alice  # noqa: F401

TIMING = ("status", "duration_ms", "auth_ms", "db_wait_ms", "db_connect_ms", "db_query_ms", "db_queries")
FIELDS = {"connection_id", "duplicate", "queued", *TIMING}


@pytest.fixture
def events():
    seen: list[dict] = []
    sink = logger.add(lambda message: seen.append(message.record), level="INFO")
    yield seen
    logger.remove(sink)


def _named(events: list[dict], name: str) -> list[dict]:
    return [record for record in events if record["message"].startswith(name + " ")]


def _request_timing(line: str) -> dict[str, int]:
    return {name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line) if name in TIMING}


def test_an_upload_and_its_duplicate_each_log_one_saved_line(
    alice: Owner, events: list[dict]  # noqa: F811
) -> None:
    name = "recibo ferretería.png"
    first = alice.upload(name=name)
    again = alice.upload(name=name)
    assert first.status_code == again.status_code == 200, again.text
    receipt = first.json()["id"]
    assert again.json()["id"] == receipt

    saved = _named(events, "document_saved")
    assert [record["extra"]["duplicate"] for record in saved] == [False, True]
    uploads = [
        record["message"]
        for record in _named(events, "request")
        if "route=/api/v1/business/receipts " in record["message"]
        and "method=POST" in record["message"]
    ]
    assert len(uploads) == 2
    for record, request_line in zip(saved, uploads, strict=True):
        logged = record["extra"]
        assert set(logged) == FIELDS
        assert logged["connection_id"] == receipt
        assert logged["queued"] is not None
        assert {name: logged[name] for name in TIMING} == _request_timing(request_line)
        for field, value in logged.items():
            assert f"{field}={value}" in record["message"], "the host shows only the message"
        assert "recibo" not in record["message"] and "ferret" not in record["message"]
