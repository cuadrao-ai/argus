from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from argus.domain.business.ledger import next_day_start
from argus.domain.business.list_version import list_version

DUE = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)
BASE = {"due_at": DUE, "space_id": "s", "person_id": "p", "capabilities": ("read",)}


def test_the_next_business_day_starts_at_midnight_in_santo_domingo():
    last_minute = datetime(2026, 11, 30, 3, 59, tzinfo=timezone.utc)
    assert next_day_start(last_minute) == datetime(
        2026, 11, 30, 4, 0, tzinfo=timezone.utc
    )
    assert next_day_start(datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)) == DUE


def test_the_version_names_the_person_their_capabilities_and_the_due_moment():
    version = list_version("m", **BASE)
    same_instant = DUE.astimezone(ZoneInfo("America/Santo_Domingo"))
    assert version == list_version("m", **{**BASE, "due_at": same_instant})
    assert version != list_version("other", **BASE)
    assert version != list_version("m", **{**BASE, "person_id": "q"})
    assert version != list_version("m", **{**BASE, "capabilities": ("read", "approve")})
    assert version != list_version("m", **{**BASE, "due_at": DUE + timedelta(days=1)})
    assert version != list_version("m", **{**BASE, "due_at": None})
