"""Removing a retained bank grant retries only transient refusals."""

from unittest.mock import Mock

import pytest
from argus.domain.ingestion.plaid.adapter import PlaidAdapter, PlaidRevocationUnavailable
from argus.domain.ingestion.plaid.client import PlaidError


@pytest.mark.parametrize(
    ("code", "status", "results", "attempts"),
    [
        ("ITEM_NOT_FOUND", 400, "already_revoked", 1),
        ("INVALID_ACCESS_TOKEN", 400, "already_revoked", 1),
        ("SERVER_ERROR", 500, None, 2),
        ("SERVER_ERROR", 500, "failed", 3),
        ("INVALID_INPUT", 400, "failed", 1),
    ],
)
def test_revoke_saved_grant(code, status, results, attempts, faker):
    client = Mock()
    secret = faker.uuid4()
    error = PlaidError(error_type="ERROR", error_code=code, status=status)
    client.item_remove.side_effect = [error, None] if results is None else error
    waits = []
    adapter = PlaidAdapter(client, sleep=waits.append)
    if results == "failed":
        with pytest.raises(PlaidRevocationUnavailable):
            adapter.revoke(None, secret)
    else:
        assert adapter.revoke(None, secret) == results
    assert client.item_remove.call_count == attempts
    assert len(waits) == attempts - 1
    if len(waits) == 2:
        assert 0 < waits[0] < waits[1]
