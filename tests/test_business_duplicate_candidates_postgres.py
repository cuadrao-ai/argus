"""On real Postgres: the dated read names what reading every receipt named,
a broken statement is seen, the type recheck is sent what whole open drafts
hold, and what both reads cost is printed before and after."""

from __future__ import annotations

import gc
from collections.abc import Callable, Iterator
from statistics import median
from time import perf_counter

import psycopg
import pytest
from argus.domain.business.actions import type_recheck
from argus.domain.business.duplicates import flag_receipt_duplicates
from argus.domain.ingestion.reconcile.store_postgres import _PostgresTx
from argus.domain.owner_scope import PERSONAL
from psycopg.rows import dict_row

from scripts.qa.hot_route_timings import DistantDatabase
from tests import test_business_actions_postgres as shared
from tests import test_financial_accounts_postgres as database
from tests.business import duplicate_history as receipts
from tests.business import open_drafts
from tests.read_size_support import MeteredDatabase
from tests.test_business_spaces_migration_postgres import connection

actions = shared.actions
users = shared.users
pytestmark = shared.pytestmark

SIZES = (20, 100, 1000)
WARM_UP, SAMPLES = 10, 15
DISTANCE_MS = 10
#: Each way of breaking the dated statement: what it loses, and what replaces it.
BROKEN = {
    "no receipt without a draft": ("or not (resolution ? 'business')", ""),
    "the anchor date": ("resolution #>> '{business,facts,occurred_on,value}'", "anchor_on::text"),
}


class _Before(_PostgresTx):
    events_dated = receipts.every


@pytest.fixture
def business(actions):  # noqa: ANN001, ANN201
    """The pool, the acting context, and a source connection of the Business
    and one outside it."""

    service, context, _ = actions
    with service.authority.pool.connection() as db:
        here = connection(db, context.owner_id, context.actor.space_id)
        elsewhere = connection(db, context.owner_id)
    return service.authority.pool, context, here, elsewhere


def _told(db, store, context, steps, strangers):  # noqa: ANN001, ANN202
    with db.transaction(force_rollback=True):
        outside = _PostgresTx(db, context.owner_id, PERSONAL)
        for step in strangers:
            receipts.arrive(outside, step)
        return receipts.told(store(db, context.owner_id, context.scope), steps)


@pytest.mark.parametrize("seed", receipts.SEEDS)
def test_the_dated_read_names_what_reading_every_receipt_named(business, faker, seed):  # noqa: ANN001
    pool, context, here, elsewhere = business
    steps, strangers = receipts.seeded(faker, seed, context.owner_id, here, elsewhere)
    with pool.connection() as db:
        dated = _told(db, _PostgresTx, context, steps, strangers)
        before = _told(db, _Before, context, steps, strangers)

    assert dated == before
    receipts.shows_every_case(steps, before)


@pytest.mark.parametrize("lost, instead", BROKEN.values(), ids=list(BROKEN))
def test_a_broken_dated_statement_names_other_receipts(  # noqa: ANN001
    business, faker, monkeypatch, lost, instead
):
    pool, context, here, elsewhere = business
    steps, strangers = receipts.seeded(faker, receipts.SEEDS[0], context.owner_id, here, elsewhere)
    arrivals = steps[: next(at for at, step in enumerate(steps) if step.does != "arrives")]
    rows, broken = _PostgresTx._rows, []

    def sent(self, statement, params):  # noqa: ANN001, ANN202
        if "occurred_on,value" in statement:
            broken.append(lost in statement)
            statement = statement.replace(lost, instead)
        return rows(self, statement, params)

    with pool.connection() as db:
        before = _told(db, _Before, context, arrivals, strangers)
        monkeypatch.setattr(_PostgresTx, "_rows", sent)
        after = _told(db, _PostgresTx, context, arrivals, strangers)

    assert broken and all(broken)
    assert after != before


def test_the_type_recheck_is_sent_what_whole_open_drafts_hold(business, faker):  # noqa: ANN001
    pool, context, here, elsewhere = business
    seen = []
    for seed in receipts.SEEDS:
        steps, _ = receipts.seeded(faker, seed, context.owner_id, here, elsewhere)
        with pool.connection() as db, db.transaction(force_rollback=True):
            tx = _PostgresTx(db, context.owner_id, context.scope)
            for step in steps:
                if step.does == "arrives":
                    receipts.arrive(tx, step)
            sent = db.cursor(row_factory=dict_row).execute(
                type_recheck._OPEN_DRAFTS, (context.owner_id, context.actor.space_id)
            ).fetchall()
            whole = tx.events(("open",))
        assert sent == open_drafts.sent(whole)
        assert len(sent) < len(whole) < len([step for step in steps if step.does == "arrives"])
        seen += sent

    for name in ("printed_parties", "document_type_detected", "dgii_qr", "fiscal"):
        assert {row[name] is None for row in seen} == {True, False}, name
    assert {row["document_type"] for row in seen} == {"recibo", "venta"}


def _reads(db, context, fresh: str, size: int) -> dict[str, Callable[[], None]]:  # noqa: ANN001
    """The two reads this measures, each as it was and as it is, and each
    proving it did its work: a check of ``fresh`` names no receipt, so it
    writes nothing, and a recheck read answers with every open draft."""

    def check(store: type[_PostgresTx]) -> Callable[[], None]:
        def checked() -> None:
            tx = store(db, context.owner_id, context.scope)
            assert flag_receipt_duplicates(tx, fresh) == ()

        return checked

    def recheck_before() -> None:
        tx = _PostgresTx(db, context.owner_id, context.scope)
        assert len(tx.events(("open",))) == size + 1

    def recheck_after() -> None:
        sent = db.cursor(row_factory=dict_row).execute(
            type_recheck._OPEN_DRAFTS, (context.owner_id, context.actor.space_id)
        )
        assert len(sent.fetchall()) == size + 1

    return {
        "duplicate check, before": check(_Before),
        "duplicate check, after": check(_PostgresTx),
        "type recheck read, before": recheck_before,
        "type recheck read, after": recheck_after,
    }


@pytest.fixture
def hops() -> Iterator[tuple[MeteredDatabase, DistantDatabase]]:
    """A hop that counts what the database sends, and one that only holds
    each answer, so the counting never weighs on a timing."""

    metered, distant = MeteredDatabase(database.DSN), DistantDatabase(database.DSN)
    try:
        yield metered, distant
    finally:
        metered.close()
        distant.close()


def _timed(reads: dict[str, Callable[[], None]]) -> dict[str, list[float]]:
    """Each read's times in ms: every read once a round, the rounds in
    alternating order. Python's collector is off meanwhile: one sweep of the
    whole test process takes longer than any read timed here."""

    taken: dict[str, list[float]] = {name: [] for name in reads}
    rounds = [list(reads.items()), list(reversed(reads.items()))]
    gc.collect()
    gc.disable()
    try:
        for sample in range(WARM_UP + SAMPLES):
            for name, read in rounds[sample % 2]:
                started = perf_counter()
                read()
                if sample >= WARM_UP:
                    taken[name].append((perf_counter() - started) * 1000)
    finally:
        gc.enable()
    return taken


def _span(taken: list[float]) -> str:
    return f"{median(taken):.1f} ({min(taken):.1f} to {max(taken):.1f})"


def test_what_the_two_reads_cost_before_and_after(business, faker, hops, capsys):  # noqa: ANN001
    """A printed measurement: it fails on a wrong answer, never on a slow one."""

    _, context, here, _ = business
    metered, distant = hops
    lines = [
        f"{'read':26} {'receipts':>8} {'stmts':>5} {'rows':>5} {'wire B':>9}"
        f" {'ms, no distance':>24} {f'ms, {DISTANCE_MS} ms a round trip':>26}"
    ]
    with psycopg.connect(metered.dsn) as counted, psycopg.connect(distant.dsn) as timed:
        for size in SIZES:
            steps = receipts.month(faker, context.owner_id, here, size)
            fresh = steps[-1].event_id
            sizes, times = {}, {}
            with counted.transaction(force_rollback=True):
                tx = _PostgresTx(counted, context.owner_id, context.scope)
                for step in steps:
                    receipts.arrive(tx, step)
                for name, read in _reads(counted, context, fresh, size).items():
                    with metered.window() as sent:
                        read()
                    sizes[name] = sent
            with timed.transaction(force_rollback=True):
                tx = _PostgresTx(timed, context.owner_id, context.scope)
                for step in steps:
                    receipts.arrive(tx, step)
                reads = _reads(timed, context, fresh, size)
                for distance in (0, DISTANCE_MS):
                    distant.delay = distance / 1000
                    times[distance] = _timed(reads)
                distant.delay = 0.0
            for name, sent in sizes.items():
                lines.append(
                    f"{name:26} {size:8d} {sent.statements:5d} {sent.rows:5d}"
                    f" {sent.wire_bytes:9d} {_span(times[0][name]):>24}"
                    f" {_span(times[DISTANCE_MS][name]):>26}"
                )
            for read in ("duplicate check", "type recheck read"):
                before, after = sizes[f"{read}, before"], sizes[f"{read}, after"]
                assert after.statements == before.statements
                assert after.rows <= before.rows and after.wire_bytes < before.wire_bytes
    assert metered.parse_error is None, metered.parse_error
    with capsys.disabled():
        print(
            f"\n== two reads before and after: median ms (lowest to highest) of {SAMPLES}"
            f" samples a side, taken in turn after {WARM_UP} warm-ups, the collector off =="
        )
        print("\n".join(lines))
