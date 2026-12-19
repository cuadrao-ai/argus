"""What assigning a held WhatsApp file may cost, in its two steps (#2952):
the request a person waits for, and the worker's landing."""

import pytest

from scripts.qa import whatsapp_assign_timings as timings
from tests import test_whatsapp_adopt_postgres as adopt

users, desk, actions, sender = adopt.users, adopt.desk, adopt.actions, adopt.sender
pool, distant = timings.pool, timings.distant
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark

#: The request costs the same for every file: it never opens the file.
#: Base, before #2952, for the same five files: 240, 240, 140, 255 and 250
#: round trips in the request, with 3 to 6 downloads and 1 or 2 uploads each.
ASSIGN = {"db_round_trips": 16}
#: The most one landing may cost. A lower count is welcome: lower its line.
LAND = {
    "read file, another owner's Business": {"db_round_trips": 157, "storage_copy": 1},
    "read file, sender's own Business": {"db_round_trips": 157, "storage_exists": 1},
    "unread file": {"db_round_trips": 74, "storage_copy": 1},
    "read photo with its rebuilt image": {"db_round_trips": 157, "storage_copy": 2},
    "read file sent twice (two held rows)": {"db_round_trips": 157, "storage_copy": 1},
}


def test_the_request_and_the_landing_stay_inside_their_budgets(
    distant, sender, monkeypatch  # noqa: ANN001
) -> None:
    measured = timings.measure(distant, sender, monkeypatch)
    assert set(measured) == set(LAND)
    for name, phases in measured.items():
        [assign], _ = phases["assign"]
        [land], _ = phases["land"]
        # The request reaches storage for nothing, and the landing moves no bytes.
        assert timings.spent(assign) == ASSIGN, name
        cost = timings.spent(land)
        assert cost.pop("storage_bytes", 0) == 0, name
        assert set(cost) == set(LAND[name]), (name, cost)
        over = {
            field: (amount, LAND[name][field])
            for field, amount in cost.items()
            if amount > LAND[name][field]
        }
        assert not over, (name, over)


def test_the_request_costs_the_same_however_large_the_file(
    distant, sender, monkeypatch  # noqa: ANN001
) -> None:
    small = timings.measure(distant, sender, monkeypatch, size=4096)
    large = timings.measure(distant, sender, monkeypatch, size=2_000_000)
    for name in small:
        [a], _ = small[name]["assign"]
        [b], _ = large[name]["assign"]
        assert timings.spent(a) == timings.spent(b) == ASSIGN, name
