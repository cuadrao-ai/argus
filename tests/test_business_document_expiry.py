from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from argus.domain.business.contracts.deletion import DeletedDocument


@pytest.mark.parametrize(("offset", "expired"), [(-1, False), (0, True), (1, True)])
def test_purge_boundary(offset, expired):
    marker = DeletedDocument(
        at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        key="boundary",
        actor={"actor_id": UUID(int=1)},
        previous_state={"state": "open", "group": "attention"},
    )
    now = marker.purge_at + timedelta(microseconds=offset)
    assert marker.expired(now) is expired
    assert marker.can_restore(now) is not expired
