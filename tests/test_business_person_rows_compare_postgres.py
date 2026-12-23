"""Temporary: the base modules and the new ones on the same seeded rows."""

from __future__ import annotations

import json
import time
import warnings
from statistics import median

import psycopg
import pytest
from argus.domain.business import custody_graph, departures
from psycopg.errors import LockNotAvailable

from tests import previous_custody_graph, previous_departures
from tests import test_business_person_rows_postgres as rows
from tests import test_financial_accounts_postgres as shared
from tests.test_business_spaces_migration_postgres import owned_space

users = rows.users
actions = rows.actions
prepared = rows.prepared
custody = rows.custody
world = rows.world
pytestmark = rows.pytestmark
EVERYONE = [*rows.NAMED, "accountant", "nobody"]


def _use(monkeypatch, module):
    monkeypatch.setattr(
        rows.departures, "PostgresBusinessDepartures", module.PostgresBusinessDepartures
    )


@pytest.mark.parametrize("name", [*EVERYONE, "creator", "neighbor"])
def test_same_result(world, name, monkeypatch):
    person, new_step = world["people"][name], departures.PostgresBusinessDepartures
    with psycopg.connect(shared.DSN) as db:
        old = previous_custody_graph.retained_dependencies(db, person)
        assert old == custody_graph.retained_dependencies(db, person)
        _use(monkeypatch, previous_departures)
        with rows._departed(db, person) as run:
            old_rows = rows._comparable(db, run)
            old_held = previous_custody_graph.retained_dependencies(db, person)
        monkeypatch.setattr(departures, "PostgresBusinessDepartures", new_step)
        with rows._departed(db, person) as run:
            assert old_rows == rows._comparable(db, run)
            assert old_held == custody_graph.retained_dependencies(db, person)
    warnings.warn(f"HELD {name} before={old} after={old_held}", stacklevel=1)


def test_base_locks_other_businesses(world, monkeypatch):
    _use(monkeypatch, previous_departures)
    with pytest.raises(LockNotAvailable):
        rows.test_departure_locks_only_rows_that_name_the_person(world)


def test_base_reads_other_rows(world):
    watched_rows = 0
    with psycopg.connect(shared.DSN) as db:
        watched = _Watched(db)
        previous_custody_graph.retained_dependencies(watched, world["people"]["nobody"])
        watched_rows = sum(len(read) for read in watched.reads)
        original = any(
            isinstance(row[0], dict) and "source_bytes" in row[0]
            for read in watched.reads
            for row in read
        )
    assert watched_rows and original
    warnings.warn(
        f"BASE READS statements={len(watched.reads)} rows={watched_rows}", stacklevel=1
    )


class _Rows(rows.Rows):
    def fetchone(self):
        return self[0] if self else None


class _Watched(rows.Watched):
    def execute(self, query, params=None):
        self.reads.append(_Rows(self.db.execute(query, params).fetchall()))
        return self.reads[-1]


def _timed(call, runs=15):
    taken = []
    for _ in range(runs):
        start = time.perf_counter()
        call()
        taken.append((time.perf_counter() - start) * 1000)
    return round(median(taken), 1)


def test_timings(world, monkeypatch):
    new_step = departures.PostgresBusinessDepartures
    report = []
    with psycopg.connect(shared.DSN) as db:

        def measure(label):
            for name in ("nobody", "removed_member", "accountant", "creator"):
                person = world["people"][name]

                def step(module, person=person):
                    monkeypatch.setattr(departures, "PostgresBusinessDepartures", module)
                    with rows._departed(db, person):
                        pass

                report.append(
                    dict(
                        world=label,
                        person=name,
                        check_base=_timed(
                            lambda p=person: previous_custody_graph.retained_dependencies(
                                db, p
                            )
                        ),
                        check_new=_timed(
                            lambda p=person: custody_graph.retained_dependencies(db, p)
                        ),
                        step_base=_timed(
                            lambda: step(previous_departures.PostgresBusinessDepartures)
                        ),
                        step_new=_timed(lambda: step(new_step)),
                    )
                )

        [(businesses,)] = db.execute("select count(*) from public.spaces").fetchall()
        measure(f"{businesses} Businesses")
        for _ in range(40):
            space = owned_space(db, world["people"]["neighbor"])
            for _ in range(25):
                rows._web_source(db, space, world["people"]["neighbor"])
        measure(f"{businesses + 40} Businesses")
        db.rollback()
    for line in report:
        warnings.warn("TIMING " + json.dumps(line), stacklevel=1)
