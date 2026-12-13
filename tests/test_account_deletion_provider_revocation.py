"""Account deletion revokes a saved mailbox grant from the captured ciphertext."""

from __future__ import annotations

import secrets

import httpx
import pytest
from argus.domain.account_deletion.provider_revocation import (
    MailGrantClient,
    MailGrantError,
    ProviderRevocation,
)
from argus.domain.ingestion.secrets import SecretBox


class _Mail:
    def __init__(self, error: MailGrantError | Exception | None = None) -> None:
        self.error = error
        self.revoked: list[str] = []

    def revoke(self, token: str) -> None:
        self.revoked.append(token)
        if self.error:
            raise self.error


def _box() -> SecretBox:
    return SecretBox(secrets.token_bytes(32))


def _revoke(revoker, envelope, source="gmail", connection_id="c-1"):  # noqa: ANN001, ANN202
    return revoker.revoke_for_deletion(
        source=source, connection_id=connection_id, external_ref="x", envelope=envelope
    )


def test_a_mailbox_token_is_opened_and_revoked(faker):
    box, mail, token = _box(), _Mail(), faker.uuid4()
    envelope = box.seal(token, source="gmail", connection_id="c-1")
    assert _revoke(ProviderRevocation(box, mail), envelope) == "revoked"
    assert mail.revoked == [token]


def test_a_failed_revoke_stays_pending_and_an_unreadable_one_is_named(faker):
    box = _box()
    envelope = box.seal(faker.uuid4(), source="gmail", connection_id="c-1")
    for error in (
        MailGrantError(status=503, reason="backend"),
        MailGrantError(status=None, reason="unreachable"),
        RuntimeError(faker.sentence()),
    ):
        assert _revoke(ProviderRevocation(box, _Mail(error)), envelope) == "failed"
    # Sealed under another key or for another connection: it does not open
    # here. A wrong key on this process looks the same as a rotated-away key,
    # so the revoker only names it; the deletion run's key check decides.
    other = _Mail()
    assert _revoke(ProviderRevocation(_box(), other), envelope) == "unreadable"
    assert (
        _revoke(ProviderRevocation(box, other), envelope, connection_id="c-2")
        == "unreadable"
    )
    # Without the sealing key nothing can be revoked: pending, not success.
    assert _revoke(ProviderRevocation(None, other), envelope) == "failed"
    assert other.revoked == []


def test_a_saved_bank_grant_stays_pending_for_the_operator(faker):
    box, mail = _box(), _Mail()
    envelope = box.seal(faker.uuid4(), source="plaid", connection_id="c-1")
    revoker = ProviderRevocation(box, mail)
    assert _revoke(revoker, envelope, source="plaid") == "failed"
    assert _revoke(revoker, None, source="plaid") == "not_applicable"
    assert mail.revoked == []


@pytest.mark.parametrize("reason", ["invalid_grant", "invalid_token"])
def test_a_grant_the_provider_no_longer_holds_is_already_revoked(faker, reason):
    box = _box()
    envelope = box.seal(faker.uuid4(), source="gmail", connection_id="c-1")
    gone = _Mail(MailGrantError(status=400, reason=reason))
    assert _revoke(ProviderRevocation(box, gone), envelope) == "already_revoked"


@pytest.mark.parametrize(
    ("answers", "outcome", "sent"),
    [
        ([(200, {})], "revoked", 1),
        ([(503, {}), (200, {})], "revoked", 2),
        ([(400, {"error": "invalid_token"})], "already_revoked", 1),
        ([(400, {"error": "invalid_request"})], "failed", 1),
        ([(503, {}), (503, {}), (503, {})], "failed", 3),
    ],
)
def test_the_revoke_call_retries_only_transient_refusals(faker, answers, outcome, sent):
    box, token = _box(), faker.uuid4()
    envelope = box.seal(token, source="gmail", connection_id="c-1")
    calls: list[tuple[str, str, bytes]] = []
    replies = iter(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.content))
        status, body = next(replies)
        return httpx.Response(status, json=body)

    waits: list[float] = []
    client = MailGrantClient(transport=httpx.MockTransport(answer), sleep=waits.append)
    try:
        assert _revoke(ProviderRevocation(box, client), envelope) == outcome
    finally:
        client.close()
    assert [call[:2] for call in calls] == [("POST", "/revoke")] * sent
    assert all(token.encode() in call[2] for call in calls)
    assert len(waits) == sent - 1
