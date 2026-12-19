"""The record builder (``DocumentsService._finish_read``) has a ceiling on its
database round trips for one receipt, on the web upload path and as a
landing runs it. A round trip is about 14 ms from the API host, so each one
added is time every read file waits. Lower a ceiling when the builder gets
cheaper; raise one only for a round trip the builder cannot do without.
``scripts/qa/record_builder_round_trips.py`` names every round trip."""

import pytest

from tests import test_business_list_reads_postgres as list_reads
from tests.record_builder_cases import CASES, Case, upload
from tests.record_builder_support import as_a_landing_builds, counting  # noqa: F401
from tests.round_trip_support import round_trips

pytestmark = list_reads.pytestmark
people = list_reads.people
listos_rig = list_reads.listos_rig
rig = list_reads.rig

#: By path, the most round trips for a read that becomes a record, and for
#: one the hand-off refuses.
CEILINGS = {"web": (47, 12), "landing": (41, 11)}


def _built(case: Case) -> bool:
    return bool(case.rows)


@pytest.mark.parametrize("path", sorted(CEILINGS))
def test_the_builder_stays_under_its_ceiling(counting, rig, path: str) -> None:  # noqa: ANN001, F811
    over = {}
    for case in CASES:
        with as_a_landing_builds(path == "landing"), round_trips(counting) as seen:
            answer = upload(rig, rig.alice, case)
        assert answer.status_code == 200, (case.name, answer.text)
        made = sum(trip.inside("_finish_read") for trip in seen)
        if made > CEILINGS[path][not _built(case)]:
            over[case.name] = made
    assert not over, f"{path}: over the ceiling {CEILINGS[path]}: {over}"
