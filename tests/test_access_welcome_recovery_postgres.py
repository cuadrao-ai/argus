"""Recovery of approval delivery without another grant or a duplicate accepted mail."""

from __future__ import annotations

import os

import pytest

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(not DSN, reason="Disposable Postgres required")
psycopg = pytest.importorskip("psycopg")

from test_access_request_postgres import (  # noqa: E402
    _notice_complete,
    _notice_reserve,
    _record,
    _request,
    _reserve,
    _role,
    _snapshot,
)
from test_access_request_postgres import (  # noqa: E402
    address as access_address,
)

address = access_address


def _expire_claim(request_id, *, past_idempotency_window=False):
    with psycopg.connect(DSN) as connection:
        connection.execute(
            """update argus_private.access_request_mail set
                approval_claim_until = case when approval_claim_id is not null
                    then now() - interval '1 second' end,
                approval_key_at = case when %s then now() - interval '25 hours'
                    else approval_key_at end
                where request_id=%s""",
            (past_idempotency_window, request_id),
        )


def test_crash_before_send_is_recoverable_with_same_idempotency_key(address):
    email = address()
    request_id = _request(email)
    initial = _reserve(request_id)
    assert _role(email)[0] == "user"
    assert _reserve(request_id)["state"] == "already_approved"
    _expire_claim(request_id)
    assert _snapshot(request_id)["state"] == "mail_failed"
    retry = _reserve(request_id)
    assert retry["send_key"] == initial["send_key"]
    assert retry["claim_id"] != initial["claim_id"]
    assert _record(request_id, initial["claim_id"], "accepted") is False
    assert _record(request_id, retry["claim_id"], "accepted") is True
    assert "claim_id" not in _reserve(request_id)


def test_definitively_failed_mail_can_retry_without_approving_again(address):
    email = address()
    request_id = _request(email)
    initial = _reserve(request_id)
    assert _record(request_id, initial["claim_id"], "failed") is True
    _expire_claim(request_id, past_idempotency_window=True)
    assert _snapshot(request_id)["state"] == "mail_failed"
    retry = _reserve(request_id)
    assert retry["send_key"] != initial["send_key"]
    assert _role(email)[0] == "user"
    assert _record(request_id, retry["claim_id"], "accepted") is True
    assert "claim_id" not in _reserve(request_id)


def test_unknown_acceptance_never_reuses_key_after_safe_retry_window(address):
    request_id = _request(address())
    initial = _reserve(request_id)
    assert _record(request_id, initial["claim_id"], "uncertain") is True
    _expire_claim(request_id, past_idempotency_window=True)
    assert _reserve(request_id)["state"] == "mail_failed"
    assert "claim_id" not in _reserve(request_id)


def test_definite_refusal_after_uncertain_attempt_does_not_clear_uncertainty(address):
    request_id = _request(address())
    initial = _reserve(request_id)
    _expire_claim(request_id)
    retry = _reserve(request_id)
    assert retry["send_key"] == initial["send_key"]
    assert _record(request_id, retry["claim_id"], "failed") is True
    _expire_claim(request_id, past_idempotency_window=True)
    assert "claim_id" not in _reserve(request_id)



def test_interrupted_notice_reuses_key_and_fences_completion(address):
    email = address()
    request_id = _request(email)
    initial = _notice_reserve(request_id)
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "update argus_private.access_request_mail set notice_claim_until=now()-interval '1 second' "
            "where request_id=%s", (request_id,),
        )
    assert _request(email) == request_id
    retry = _notice_reserve(request_id)
    assert retry["send_key"] == initial["send_key"]
    assert retry["claim_id"] != initial["claim_id"]
    assert not _notice_complete(request_id, initial["claim_id"], "accepted")
    assert _notice_complete(request_id, retry["claim_id"], "accepted")
    assert _request(email) is None


def test_notice_with_unknown_acceptance_cannot_change_key_after_expiry(address):
    request_id = _request(address())
    initial = _notice_reserve(request_id)
    assert _notice_complete(request_id, initial["claim_id"], "uncertain")
    retry = _notice_reserve(request_id)
    assert retry["send_key"] == initial["send_key"]
    assert _notice_complete(request_id, retry["claim_id"], "failed")
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "update argus_private.access_request_mail set notice_key_at=now()-interval '25 hours' "
            "where request_id=%s", (request_id,),
        )
    assert _notice_reserve(request_id) is None
