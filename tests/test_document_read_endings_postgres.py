"""On real Postgres, through the real app: the ending of a Business read is
the same wherever the database stops answering. Before each pool borrow of
the ending in turn another holder has every connection of the pool, and each
borrow in turn commits while its answer is lost. The file, its connection,
its record's readiness stamp, the provider calls and the log lines are then
what a read that nothing stopped leaves. An ending also costs no more round
trips or borrows than its ceiling, and writes its outcome outside the
Business owner lock."""

from __future__ import annotations

from hashlib import sha256
from itertools import count

import psycopg
import pytest
from argus.domain.business.actions import listos
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents import failures

from tests import test_business_list_reads_postgres as list_reads
from tests import test_financial_accounts_postgres as shared
from tests.business_list_mix import _as, _upload, stubbed
from tests.ingestion.test_document_read_endings import differences
from tests.record_builder_cases import CASES
from tests.record_builder_support import counting  # noqa: F401
from tests.round_trip_support import round_trips
from tests.stopped_database_support import ENDING, heard, no_wait, said, stopped
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = list_reads.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig

UNREADABLE = next(case for case in CASES if case.name == "unreadable_read")
#: By ending, whether the provider's read is one the hand-off takes.
ENDINGS = {"finished Business read": True, "refused Business file": False}
#: By ending, the most database round trips it makes and the most connections
#: it borrows for them. Lower one when the ending gets cheaper; raise one only
#: for a round trip the ending cannot do without.
CEILINGS = {"finished Business read": (68, 9), "refused Business file": (40, 8)}
_OWNER_LOCK = (
    "select exists (select 1 from pg_locks l where l.locktype='advisory'"
    " and l.granted and l.objsubid=1"
    " and l.classid=((hashtextextended(%(name)s,0) >> 32) & 4294967295)::oid"
    " and l.objid=(hashtextextended(%(name)s,0) & 4294967295)::oid)"
)


def _read(rig, index: int, readable: bool) -> str:  # noqa: ANN001
    """One new file through the product upload, and its read: the file's id."""
    content = stubbed(rig, index, lambda index, day: {})
    if not readable:
        rig.stub.reads[sha256(content).hexdigest()] = (UNREADABLE.details, UNREADABLE.rows)
    rig.stub.readable = readable
    uploaded = _upload(_as(rig, rig.alice), content)
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


def _left(rig, receipt: str, lines: list[str]) -> dict[str, object]:  # noqa: ANN001
    """What a read left of one file, as a person and the next read find it."""
    documents = rig.documents
    owner = documents.store.owner(connection_id=receipt)
    draft = documents.store.draft(user_id=owner, connection_id=receipt)
    row = documents.hub.connections.get_any_scope(user_id=owner, connection_id=receipt)
    shown = rig.client.get(f"{API}/business/receipts/{receipt}", headers=rig.alice.headers)
    assert shown.status_code == 200, shown.text
    record = shown.json().get("draft_id")
    with psycopg.connect(shared.DSN) as db:
        stamped = record and db.execute(
            "select resolution ? 'read_group' from public.financial_import_events"
            " where id=%s",
            (record,),
        ).fetchone()[0]
    return {
        "file": (draft.status, draft.error_code),
        "connection": (row.status, row.last_error_code, row.cursor, row.lease_holder),
        "record": (record is not None, stamped),
        "provider calls": rig.stub.calls.count(receipt),
        "said": said(lines, receipt),
    }


@pytest.mark.parametrize("name", sorted(ENDINGS))
def test_an_ending_is_the_same_wherever_the_database_stops(
    rig, monkeypatch: pytest.MonkeyPatch, name: str  # noqa: ANN001
) -> None:
    monkeypatch.setattr(failures, "pause", no_wait)
    files, wrong = count(1), {}
    with heard() as lines:
        with stopped() as whole:
            receipt = _read(rig, next(files), ENDINGS[name])
        clean = _left(rig, receipt, lines)
        assert whole.borrows and clean["provider calls"] == 1, (whole, clean)
        for first in range(1, whole.borrows + 1):
            for lost in (False, True):
                with stopped(first, lost=lost) as run:
                    receipt = _read(rig, next(files), ENDINGS[name])
                stop = f"borrow {first}, {'its answer lost' if lost else 'the pool empty'}"
                # The hand-off that refuses a read commits nothing to lose.
                assert run.stopped + run.raised == 1, f"{name}: nothing stopped at {stop}"
                if found := differences(_left(rig, receipt, lines), clean):
                    wrong[stop] = found
    assert not wrong, f"{name}, of {whole.borrows} borrows, as (left, expected): {wrong}"


@pytest.mark.parametrize("name", sorted(ENDINGS))
def test_an_ending_stays_under_its_ceiling(counting, rig, name: str) -> None:  # noqa: ANN001, F811
    with round_trips(counting) as trips, stopped() as whole:
        _read(rig, 1, ENDINGS[name])
    cost = (sum(any(trip.inside(step) for step in ENDING) for trip in trips), whole.borrows)
    most = CEILINGS[name]
    assert cost[0] <= most[0] and cost[1] <= most[1], (
        f"{name}: {cost[0]} round trips on {cost[1]} borrows, over the ceiling {most}"
    )


def test_a_read_writes_its_outcome_outside_the_owner_lock(
    rig, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    """The readiness stamp takes the Business owner lock, so the probe sees
    one that is held. The outcome is written with none."""
    held: dict[str, bool] = {}
    success, standings = PostgresConnectionRepository.record_success, listos.draft_standings

    def locked() -> bool:
        with psycopg.connect(shared.DSN) as db:
            name = f"financial_import:{rig.alice.id}"
            return db.execute(_OWNER_LOCK, {"name": name}).fetchone()[0]

    def at_the_outcome(self, **written):  # noqa: ANN001, ANN003, ANN202
        held["outcome"] = locked()
        return success(self, **written)

    def at_the_stamp(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        held["stamp"] = locked()
        return standings(*args, **kwargs)

    monkeypatch.setattr(PostgresConnectionRepository, "record_success", at_the_outcome)
    monkeypatch.setattr(listos, "draft_standings", at_the_stamp)

    _read(rig, 1, True)

    assert held == {"outcome": False, "stamp": True}, held
