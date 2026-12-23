"""One-off base against head feed timing for the pull request; not kept."""

from __future__ import annotations

import statistics
import time
import warnings

import pytest
from argus.domain.business.activity import queries
from psycopg import Connection

from tests import test_business_activity_postgres as activity
from tests import test_financial_accounts_postgres as shared
from tests.test_business_activity_reading_off_postgres import (
    authority,  # noqa: F401
    business,  # noqa: F401
    people,  # noqa: F401
    switch,  # noqa: F401
)

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


def test_feed_timing(people, business, switch, monkeypatch):  # noqa: F811
    head = {"page": queries._PAGE, "facets": queries._FACETS}
    parts = {name: queries._events(page=name == "page") for name in head}
    kept = tuple(s for s in queries._EVENT_SOURCES if "reading-off" not in s)
    assert len(kept) == len(queries._EVENT_SOURCES) - 1
    monkeypatch.setattr(queries, "_EVENT_SOURCES", kept)
    base = {
        name: head[name].replace(parts[name], queries._events(page=name == "page"))
        for name in head
    }
    for _ in range(10):
        switch("owner", True)
        switch("admin", False)
    params = {
        "space_id": business, "only": None, "hidden": [], "since": None, "until": None,
        "actors": None, "before_at": None, "before_id": None, "limit": 26,
    }
    lines = []
    with Connection.connect(shared.DSN) as db:
        activity.receipt(db, business, people["owner"], {"action": "review_draft"})
        db.execute(
            "insert into public.business_action_receipts"
            " (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome, created_at)"
            " select space_id, actor_id, actor, 'timing-' || n, input_hash, command, outcome,"
            " created_at - n * interval '1 second'"
            " from public.business_action_receipts, generate_series(1, 10000) as n"
            " where space_id = %s and command->>'action' = 'review_draft'",
            (business,),
        )
        db.execute("analyze public.business_action_receipts")
        for name in head:
            assert base[name] != head[name]
            off = [
                sum("receipt_reading_disabled" in map(str, row) for row in db.execute(q, params))
                for q in (base[name], head[name])
            ]
            runs = {"base": [], "head": []}
            for turn in range(60):
                order = (("base", base[name]), ("head", head[name]))
                for side, query in order if turn % 2 else order[::-1]:
                    started = time.perf_counter()
                    db.execute(query, params).fetchall()
                    runs[side].append((time.perf_counter() - started) * 1000)
            lines.append(
                f"TIMING {name}: "
                + ", ".join(
                    f"{side} median {statistics.median(v):.3f} ms (min {min(v):.3f})"
                    for side, v in runs.items()
                )
                + f"; turn-off rows base/head {off}"
            )
            for side, query in (("base", base[name]), ("head", head[name])):
                plan = db.execute("explain (analyze, buffers) " + query, params)
                lines.append(f"PLAN {name} {side}")
                lines += [
                    row[0][:170] for row in plan
                    if any(w in row[0] for w in ("Scan", "Buffers", "Join", "Loop", "Time", "Sort "))
                ]
        db.rollback()
    warnings.warn("\n" + "\n".join(lines), stacklevel=1)
