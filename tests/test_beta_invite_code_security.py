"""#789: keyed code digests, code entropy, fail-closed secret, lookup limits.

No database here, so these run in backend-checks. The real-Postgres side
(private digest table, rotation, rehash, client exposure) is in
tests/test_invite_code_security_postgres.py.
"""

# Ruff sees imported pytest fixtures shadowed by fixture parameters.
# ruff: noqa: F811
from __future__ import annotations

import hashlib
import math
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from argus.api import beta_invites as surface
from argus.api import invite_limits
from argus.api import state as api_state
from argus.api.main import app
from argus.api.routers.ops import _invite_code_check
from argus.api.shortcuts_limits import WeightedWindow
from argus.domain.business.beta_invites.errors import (
    InvitationConsumed,
    InvitationNotFound,
    InviteCodesUnavailable,
    VerifiedUserRequired,
)
from argus.domain.business.beta_invites.invite_codes import (
    CODE_ALPHABET,
    CODE_LENGTH,
    CodeHasher,
    InviteSettings,
    format_code,
    new_code,
    normalize_code,
)
from argus.domain.business.beta_invites.invite_schemas import InvitePreview, RedeemResult
from argus.domain.business.beta_invites.invites import verified_user
from fastapi import HTTPException
from fastapi.testclient import TestClient

from tests.beta_invite_fixtures import (  # noqa: F401 - shared fixtures
    ALICE,
    TEST_CODE_SECRET,
)
from tests.beta_invite_fixtures import (
    alice as alice,
)
from tests.beta_invite_fixtures import (
    bob as bob,
)
from tests.beta_invite_fixtures import (
    client as client,
)
from tests.beta_invite_fixtures import (
    gateway as gateway,
)
from tests.beta_invite_fixtures import (
    identities as identities,
)
from tests.beta_invite_fixtures import (
    invite_code_secret as invite_code_secret,
)
from tests.beta_invite_fixtures import (
    surface_env as surface_env,
)

SECRET_A = "test-secret-a-7Qm2Vx9Lp4Rt8Wz3Ny6Kb1Hd5"
SECRET_B = "test-secret-b-3Fj8Ns2Gc7Yq5Ue9Ta4Lw6Mx1"


# -- Digests ------------------------------------------------------------------


def test_digest_is_keyed_versioned_and_names_its_key():
    a = CodeHasher.from_secrets(SECRET_A)
    b = CodeHasher.from_secrets(SECRET_B)
    code = new_code()
    digest = a.digest(code)
    version, key_id, mac = digest.split(".")
    assert version == "v2" and len(key_id) == 8 and len(mac) == 64
    assert key_id == a.current.key_id and SECRET_A not in digest
    # The same code under another secret is a different digest: a stolen table
    # cannot be matched without the secret, and one secret cannot find another's.
    assert b.digest(code) != digest
    assert a.digest(code) == digest  # deterministic, so it can be looked up
    import hmac

    expected = hmac.new(
        SECRET_A.encode(), f"argus-invite-code:v2:{code}".encode(), hashlib.sha256
    ).hexdigest()
    assert mac == expected  # HMAC-SHA-256 under the secret, nothing else
    assert b.digest(code).split(".")[2] != mac

    assert (
        hashlib.sha256(f"argus-invite-code:v1:{code}".encode()).hexdigest() not in digest
    )
    assert "secret" not in repr(a.current) and SECRET_A not in repr(a)


def test_rotation_looks_up_under_current_then_previous():
    rotated = CodeHasher.from_secrets(SECRET_B, SECRET_A)
    code = new_code()
    assert rotated.candidates(code) == [
        CodeHasher.from_secrets(SECRET_B).digest(code),
        CodeHasher.from_secrets(SECRET_A).digest(code),
    ]
    assert rotated.digest(code) == rotated.candidates(code)[0]
    same = CodeHasher.from_secrets(SECRET_A, SECRET_A)
    assert same.previous is None and len(same.candidates(code)) == 1


@pytest.mark.parametrize("secret", [None, "", "   ", "short-secret"])
def test_missing_or_short_secret_fails_closed(secret, monkeypatch):
    with pytest.raises(InviteCodesUnavailable):
        CodeHasher.from_secrets(secret)
    if secret is None:
        monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET", raising=False)
    else:
        monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", secret)
    with pytest.raises(InviteCodesUnavailable):
        CodeHasher.from_env()


def test_skewed_secret_fails_the_entropy_floor():
    """Ten distinct characters cannot substitute for the 96-bit estimate."""
    secret = "a" * 23 + "bcdefghij"
    assert len(secret) == 32 and len(set(secret)) == 10
    with pytest.raises(InviteCodesUnavailable, match="placeholder"):
        CodeHasher.from_secrets(secret)
    with pytest.raises(InviteCodesUnavailable, match="placeholder"):
        CodeHasher.from_secrets(SECRET_A, secret)


def test_short_previous_secret_also_fails_closed():
    with pytest.raises(InviteCodesUnavailable):
        CodeHasher.from_secrets(SECRET_A, "too-short")


@pytest.mark.parametrize(
    "placeholder",
    ["a" * 32, "a" * 64, "ab" * 24, "changeme" * 6, "secret12" * 5],
)
def test_placeholder_secrets_are_refused(placeholder, monkeypatch):
    """Priya: a long but trivial secret must not pass the length check alone."""
    assert len(placeholder) >= 32
    with pytest.raises(InviteCodesUnavailable, match="placeholder"):
        CodeHasher.from_secrets(placeholder)
    with pytest.raises(InviteCodesUnavailable, match="placeholder"):
        CodeHasher.from_secrets(SECRET_A, placeholder)
    monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", placeholder)
    from argus.domain.business.beta_invites.invite_codes import code_secret_problem

    assert "placeholder" in (code_secret_problem() or "")


@pytest.mark.parametrize(
    "generated",
    [
        "3q2+7wB9xY0kLmN4pQrStUvWxYz1A2b3C4d5E6f7G8h9I0jK1lM2nO3pQ4rS5tU6",  # base64
        "9f86d081884c7d659a2feaa0c55ad015",  # 32 hex characters
        TEST_CODE_SECRET,
    ],
)
def test_generated_secrets_pass_the_floor(generated):
    assert CodeHasher.from_secrets(generated).current.key_id


# -- Entropy ------------------------------------------------------------------


def test_code_has_sixty_bits_in_a_typeable_shape():
    assert len(CODE_ALPHABET) == 32 and CODE_LENGTH == 12
    assert math.log2(len(CODE_ALPHABET) ** CODE_LENGTH) == 60
    code = new_code()
    shown = format_code(code)
    assert len(shown) == 14 and shown[4] == shown[9] == "-"
    assert normalize_code(shown.lower().replace("-", " ")) == code
    assert normalize_code("ABCD-EFGH") is None  # #788's 8-character shape


def test_beta_codes_normalize_typing_and_reject_malformed_codes():
    assert normalize_code(" abcd-efgh-jkmn ") == "ABCDEFGHJKMN"
    assert normalize_code("oiLu-0000-0000") == "011V00000000"
    assert normalize_code("ABC") is None
    assert normalize_code("ABCD-EFGH-JKM!") is None


def test_beta_caller_requires_a_verified_uuid():
    founder_id = "c00da001-0000-4000-8000-000000000000"
    assert verified_user(founder_id.upper()) == founder_id
    for missing in (None, "", "  ", "not-a-uuid", ALICE):
        with pytest.raises(VerifiedUserRequired):
            verified_user(missing)
    for settings in (InviteSettings(), InviteSettings(founder_user_id="")):
        assert not settings.is_founder(founder_id)
        assert not settings.is_founder(None)


# -- Fail closed at startup and readiness -------------------------------------


def test_readiness_fails_when_a_code_flag_is_on_without_the_secret(monkeypatch):
    for flag in (
        "CUADRAO_BETA_INVITES_ENABLED",
        "CUADRAO_BETA_INVITE_GATE_ENABLED",
    ):
        monkeypatch.delenv(flag, raising=False)
    monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET", raising=False)
    assert _invite_code_check() is None  # every code flag off: no extra check
    monkeypatch.setenv("CUADRAO_BETA_INVITE_GATE_ENABLED", "true")
    check = _invite_code_check()
    assert check["status"] == "degraded"
    assert check["reason"] == "invite_code_secret_unusable"
    monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", TEST_CODE_SECRET)
    assert _invite_code_check()["status"] == "ready"


def test_beta_invites_start_closed_without_the_secret(monkeypatch):
    """Priya: start_invites (beta, group link, gate) must fail closed too."""
    monkeypatch.setenv("CUADRAO_BETA_INVITES_ENABLED", "true")
    monkeypatch.setattr(api_state, "PERSISTENCE_MODE", "supabase")
    monkeypatch.setattr(api_state, "DATABASE_URL", "postgresql://unused/argus")
    pools: list[object] = []

    def _pool(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        pools.append(args)
        return MagicMock()

    monkeypatch.setattr("argus.api.business_database.TimedConnectionPool", _pool)
    try:
        monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET", raising=False)
        surface.start_invites()
        assert surface.invites_store() is None and pools == []

        monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", "a" * 40)  # placeholder
        surface.start_invites()
        assert surface.invites_store() is None and pools == []

        # Control: with a usable secret the same start does open the store.
        monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", TEST_CODE_SECRET)
        surface.start_invites()
        assert surface.invites_store() is not None and len(pools) == 1
    finally:
        surface.configure_invites_store(None)


def test_readiness_runs_the_invite_code_check(monkeypatch):
    """Priya: prove /internal/readiness itself calls _invite_code_check."""

    from argus.api.routers import ops

    gateway = MagicMock()
    gateway.health_check.return_value = {"status": "ready", "duration_ms": 1}
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    monkeypatch.setenv("CUADRAO_OPS_TOKEN", "test-ops-token")
    monkeypatch.setenv("CUADRAO_BETA_INVITES_ENABLED", "true")
    monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET", raising=False)
    calls: list[object] = []
    real_check = ops._invite_code_check  # noqa: SLF001

    def _spy():  # noqa: ANN202
        result = real_check()
        calls.append(result)
        return result

    monkeypatch.setattr(ops, "_invite_code_check", _spy)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-ops-token"}

    response = client.get("/internal/readiness", headers=headers)
    assert calls, "readiness never ran the invite code check"
    assert response.status_code == 503
    checks = {check["name"]: check for check in response.json()["checks"]}
    assert checks["invite_codes"]["status"] == "degraded"
    assert checks["invite_codes"]["reason"] == "invite_code_secret_unusable"
    assert all(
        check["status"] == "ready"
        for name, check in checks.items()
        if name != "invite_codes"
    )

    monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", TEST_CODE_SECRET)
    response = client.get("/internal/readiness", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


# -- Lookup rate limits -------------------------------------------------------


class _FakeInviteStore:
    """Synthetic open, consumed and missing beta invites."""

    def __init__(self, founder: str) -> None:
        self.settings = InviteSettings(founder_user_id=founder)
        self.open_code = format_code(new_code())
        self.closed_code = format_code(new_code())
        self.codes = {self.open_code, self.closed_code}
        self.calls = 0

    def _lookup(self, code: str | None) -> bool:
        self.calls += 1
        if code not in self.codes:
            raise InvitationNotFound()
        return code == self.open_code

    def preview(self, *, token: str | None, code: str | None) -> InvitePreview:
        return InvitePreview(
            kind="beta",
            available=self._lookup(code),
            expires_at=datetime(2035, 1, 1, tzinfo=timezone.utc),
        )

    def redeem(
        self, *, user_id: str, token: str | None, code: str | None
    ) -> RedeemResult:
        if not self._lookup(code):
            raise InvitationConsumed()
        return RedeemResult(admitted=True, outcome="admitted", kind="beta")


@pytest.fixture
def beta_store(client, identities, monkeypatch) -> Iterator[_FakeInviteStore]:
    monkeypatch.setenv("CUADRAO_BETA_INVITES_ENABLED", "true")
    store = _FakeInviteStore(founder=identities[ALICE]["id"])
    surface.configure_invites_store(store)
    try:
        yield store
    finally:
        surface.configure_invites_store(None)


@pytest.fixture(params=["/invites/preview", "/invites/redeem"], ids=["preview", "redeem"])
def lookup_path(request: pytest.FixtureRequest) -> str:
    return request.param


def _expect_rate_limit(response, within: int) -> None:  # noqa: ANN001
    assert response.status_code == 429
    assert response.json()["code"] == "invite_rate_limited"
    assert 0 < int(response.headers["Retry-After"]) <= within


def test_beta_lookups_are_limited_with_no_founder_bypass(
    alice, bob, beta_store, lookup_path
):
    # Alice is the founder; the account limit still applies to her on a new IP.
    limit, window, _ = invite_limits.FAILED_PER_ACCOUNT[0]
    for _ in range(limit):
        assert (
            alice.write(
                lookup_path, {"code": format_code(new_code())}, ip="192.0.2.20"
            ).status_code
            == 404
        )
    valid = {"code": beta_store.open_code}
    _expect_rate_limit(alice.write(lookup_path, valid, ip="192.0.2.21"), window)
    assert beta_store.calls == limit
    assert bob.write(lookup_path, valid, ip="192.0.2.20").status_code == 200


def test_failed_guesses_trip_the_ip_limit_and_spare_other_ips(
    alice, bob, beta_store, lookup_path, monkeypatch
):
    limit, window, _ = invite_limits.FAILED_PER_IP[0]
    monkeypatch.setattr(
        invite_limits, "FAILED_PER_ACCOUNT", ((limit + 2, window, WeightedWindow()),)
    )
    for _ in range(limit):
        assert (
            bob.write(
                lookup_path, {"code": format_code(new_code())}, ip="203.0.113.7"
            ).status_code
            == 404
        )
    valid = {"code": beta_store.open_code}
    _expect_rate_limit(bob.write(lookup_path, valid, ip="203.0.113.7"), window)
    _expect_rate_limit(alice.write(lookup_path, valid, ip="203.0.113.7"), window)
    assert beta_store.calls == limit
    assert bob.write(lookup_path, valid, ip="203.0.113.8").status_code == 200


def test_token_guesses_count_too(bob, beta_store, lookup_path):
    limit, window, _ = invite_limits.FAILED_PER_ACCOUNT[0]
    for _ in range(limit):
        response = bob.write(lookup_path, {"token": "x" * 43}, ip="198.51.100.2")
        assert response.status_code == 404
    _expect_rate_limit(
        bob.write(lookup_path, {"token": "y" * 43}, ip="198.51.100.3"), window
    )
    assert beta_store.calls == limit


def _expect_closed(response, path: str) -> None:  # noqa: ANN001
    if path == "/invites/preview":
        assert response.status_code == 200 and response.json()["available"] is False
    else:
        assert (
            response.status_code == 409
            and response.json()["code"] == "invitation_consumed"
        )


def test_found_but_closed_invites_cost_no_failure(bob, beta_store, lookup_path):
    tries = invite_limits.FAILED_PER_ACCOUNT[0][0] + 2
    for _ in range(tries):
        _expect_closed(
            bob.write(lookup_path, {"code": beta_store.closed_code}, ip="198.51.100.4"),
            lookup_path,
        )
    assert beta_store.calls == tries
    assert (
        bob.write(
            lookup_path, {"code": beta_store.open_code}, ip="198.51.100.4"
        ).status_code
        == 200
    )


def test_request_budget_caps_lookups_of_any_outcome(alice, bob, beta_store, lookup_path):
    ip = "192.0.2.10"
    limit = invite_limits.REQUESTS_PER_MINUTE
    valid = {"code": beta_store.open_code}
    assert (
        bob.write(lookup_path, {"code": format_code(new_code())}, ip=ip).status_code
        == 404
    )
    _expect_closed(
        bob.write(lookup_path, {"code": beta_store.closed_code}, ip=ip), lookup_path
    )
    for _ in range(limit - 2):
        assert bob.write(lookup_path, valid, ip=ip).status_code == 200
    _expect_rate_limit(bob.write(lookup_path, valid, ip="192.0.2.11"), 60)
    _expect_rate_limit(alice.write(lookup_path, valid, ip=ip), 60)
    assert beta_store.calls == limit


@pytest.mark.parametrize("body", [{}, {"token": "x" * 43, "code": "ABCD-EFGH-JKMN"}])
def test_beta_lookup_requires_exactly_one_secret(bob, beta_store, lookup_path, body):
    assert bob.write(lookup_path, body).status_code == 422
    assert beta_store.calls == 0


def test_limiter_keys_use_the_trusted_client_ip_helper():
    request = MagicMock()
    request.headers = {"CF-Connecting-IP": "198.51.100.77", "X-Forwarded-For": "10.0.0.1"}
    request.client.host = "127.0.0.1"
    ip_key, user_key = invite_limits._keys(request, "user-1")  # noqa: SLF001
    assert (
        ip_key == "invite-code:ip:198.51.100.77" and user_key == "invite-code:user:user-1"
    )


def _mock_request(ip: str) -> MagicMock:
    request = MagicMock()
    request.headers = {"CF-Connecting-IP": ip}
    request.client.host = "127.0.0.1"
    return request


def test_concurrent_guesses_cannot_run_past_the_failure_budget():
    """Codex P2 on #794: every lookup reserves its failure before it runs.

    All guesses start together and stay in flight until every one has been
    admitted or refused, so a check-then-charge limiter would let all of them
    through. Exactly the account budget may be in flight at once.
    """
    limit = invite_limits.FAILED_PER_ACCOUNT[0][0]
    total = limit + 5
    start = threading.Barrier(total)
    release = threading.Event()
    outcomes: list[object] = []
    lock = threading.Lock()

    def unknown() -> None:
        raise InvitationNotFound()

    def guess(n: int) -> None:
        start.wait(timeout=5)
        try:
            with invite_limits.attempt(_mock_request(f"192.0.2.{n}"), "user-1") as lookup:
                with lock:
                    outcomes.append("in_flight")
                release.wait(timeout=5)
                lookup.wrap(unknown)()
        except InvitationNotFound:
            pass
        except HTTPException as refused:
            with lock:
                outcomes.append(refused.status_code)

    threads = [threading.Thread(target=guess, args=(n,)) for n in range(total)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 5
    while len(outcomes) < total and time.monotonic() < deadline:
        time.sleep(0.01)
    release.set()
    for thread in threads:
        thread.join(timeout=5)

    assert outcomes.count("in_flight") == limit
    assert outcomes.count(429) == total - limit
    with pytest.raises(HTTPException) as after:
        with invite_limits.attempt(_mock_request("192.0.2.200"), "user-1"):
            pass
    assert after.value.status_code == 429  # the reservations were kept as failures


def test_a_reservation_is_refunded_when_the_lookup_finds_or_never_runs():
    limit = invite_limits.FAILED_PER_ACCOUNT[0][0]
    request = _mock_request("192.0.2.50")
    # Found an invitation, or never ran (an idempotent replay): no charge.
    # (Within the 30 a minute request budget.)
    for n in range(limit + 2):
        with invite_limits.attempt(request, "user-2") as lookup:
            if n % 2:
                lookup.wrap(lambda: "found")()
    for _ in range(limit):
        with pytest.raises(InvitationNotFound):
            with invite_limits.attempt(request, "user-2") as lookup:
                lookup.wrap(_raise_not_found)()
    with pytest.raises(HTTPException):
        with invite_limits.attempt(request, "user-2"):
            pass


def _raise_not_found() -> None:
    raise InvitationNotFound()


def test_weighted_window_refund_gives_back_the_newest_matching_spend():
    window = WeightedWindow()
    assert window.spend("k", 1, limit=2, window=60) is None
    assert window.spend("k", 1, limit=2, window=60) is None
    assert window.spend("k", 1, limit=2, window=60) is not None
    window.refund("k", 1, window=60)
    assert window.spend("k", 1, limit=2, window=60) is None
    window.refund("missing", 1, window=60)  # nothing to give back is a no-op


def test_secrets_load_through_pydantic_settings_and_never_show(monkeypatch):
    """Codex P1 on #794: the secrets come from one validated settings model."""
    from argus.domain.business.beta_invites.invite_codes import (
        CODE_SECRET_ENV,
        CODE_SECRET_PREVIOUS_ENV,
        InviteCodeSecretSettings,
    )

    old = "previous-invite-code-secret-0123456789abcdef"
    monkeypatch.setenv(CODE_SECRET_PREVIOUS_ENV, old)
    settings = InviteCodeSecretSettings()
    assert settings.secret is not None
    assert settings.secret.get_secret_value() == TEST_CODE_SECRET
    assert settings.secret_previous is not None
    assert settings.secret_previous.get_secret_value() == old
    assert TEST_CODE_SECRET not in repr(settings) and old not in repr(settings)
    hasher = CodeHasher.from_env()
    assert hasher.current == CodeHasher.from_secrets(TEST_CODE_SECRET).current
    assert hasher.previous is not None
    monkeypatch.delenv(CODE_SECRET_ENV)
    assert InviteCodeSecretSettings().secret is None
    with pytest.raises(InviteCodesUnavailable):
        CodeHasher.from_env()


def test_hasher_reads_only_the_settings_model(monkeypatch):
    """No raw environment read: from_env uses whatever the settings model loads."""
    from argus.domain.business.beta_invites import invite_codes
    from pydantic import SecretStr

    loaded = "settings-model-invite-code-secret-0123456789"

    class _Loaded(invite_codes.InviteCodeSecretSettings):
        def __init__(self) -> None:
            super().__init__(secret=SecretStr(loaded), secret_previous=None)

    monkeypatch.setattr(invite_codes, "InviteCodeSecretSettings", _Loaded)
    assert CodeHasher.from_env() == CodeHasher.from_secrets(loaded)
