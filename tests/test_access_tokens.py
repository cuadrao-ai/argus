"""The local sign-in token check: the published key set decides the algorithm,
and nothing but the key set is ever fetched."""

from __future__ import annotations

import base64
import json
import threading
import time
from uuid import UUID

import jwt
import pytest
from argus.api.access_tokens import TokenRefused, VerifiedToken
from faker import Faker

from tests.access_token_support import Clock, KeySetServer, SigningKey, verifier_for


@pytest.fixture
def ids(faker: Faker) -> dict[str, str]:
    return {"sub": faker.uuid4(), "session_id": faker.uuid4()}


@pytest.mark.parametrize("make_key", [SigningKey.es256, SigningKey.rs256], ids=["ES256", "RS256"])
def test_a_token_signed_by_a_published_key_is_verified(make_key, ids) -> None:  # noqa: ANN001
    key = make_key()
    server = KeySetServer([key.public_jwk()])

    verified = verifier_for(server).verify(key.sign(**ids))

    assert verified == VerifiedToken(UUID(ids["sub"]), UUID(ids["session_id"]))


@pytest.mark.parametrize("algorithm", ["HS256", "none"])
def test_a_symmetric_or_unsigned_token_is_refused_before_any_key_lookup(
    algorithm: str, ids: dict[str, str], faker: Faker
) -> None:
    server = KeySetServer([SigningKey.es256().public_jwk()])
    secret = faker.password(length=40) if algorithm == "HS256" else None
    token = jwt.encode(
        {**ids, "aud": "authenticated", "exp": 4_102_444_800},
        secret,
        algorithm=algorithm,
        headers={"kid": faker.uuid4()},
    )

    assert verifier_for(server).verify(token) == TokenRefused("algorithm")
    assert server.fetches == 0


def _tampered(token: str, sub: str) -> str:
    header, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    forged = base64.urlsafe_b64encode(json.dumps({**claims, "sub": sub}).encode())
    return ".".join((header, forged.decode().rstrip("="), signature))


@pytest.mark.parametrize(
    ("shape", "reason"),
    [
        ("tampered", "signature"),
        ("wrong_issuer", "issuer"),
        ("wrong_audience", "audience"),
        ("no_sub", "claims"),
        ("no_session_id", "claims"),
        ("no_exp", "claims"),
        ("sub_not_a_uuid", "claims"),
        ("expired_beyond_leeway", "expired"),
        ("not_a_token", "malformed"),
    ],
)
def test_a_token_that_does_not_check_out_is_refused(
    shape: str, reason: str, ids: dict[str, str], faker: Faker
) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    token = {
        "tampered": lambda: _tampered(key.sign(**ids), faker.uuid4()),
        "wrong_issuer": lambda: key.sign(**ids, issuer="https://otro.example.test/auth/v1"),
        "wrong_audience": lambda: key.sign(**ids, audience="anon"),
        "no_sub": lambda: key.sign(**ids, drop=("sub",)),
        "no_session_id": lambda: key.sign(**ids, drop=("session_id",)),
        "no_exp": lambda: key.sign(**ids, drop=("exp",)),
        "sub_not_a_uuid": lambda: key.sign(sub=faker.user_name(), session_id=ids["session_id"]),
        "expired_beyond_leeway": lambda: key.sign(**ids, expires_in=-35),
        "not_a_token": lambda: faker.pystr(min_chars=20, max_chars=40),
    }[shape]()

    assert verifier_for(server).verify(token) == TokenRefused(reason)


def test_a_token_expired_inside_the_leeway_is_accepted(ids: dict[str, str]) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])

    verified = verifier_for(server).verify(key.sign(**ids, expires_in=-25))

    assert isinstance(verified, VerifiedToken)


def test_an_unknown_key_refetches_once_then_waits_out_the_cooldown(ids: dict[str, str]) -> None:
    known, unknown = SigningKey.es256(), SigningKey.es256()
    server = KeySetServer([known.public_jwk()])
    clock = Clock()
    verifier = verifier_for(server, monotonic=clock)
    assert isinstance(verifier.verify(known.sign(**ids)), VerifiedToken)
    assert server.fetches == 1

    assert verifier.verify(unknown.sign(**ids)) == TokenRefused("unknown_key")
    assert server.fetches == 2
    clock.advance(29)
    assert verifier.verify(unknown.sign(**ids)) == TokenRefused("unknown_key")
    assert server.fetches == 2
    assert isinstance(verifier.verify(known.sign(**ids)), VerifiedToken)

    clock.advance(1)
    assert verifier.verify(unknown.sign(**ids)) == TokenRefused("unknown_key")
    assert server.fetches == 3


def test_a_rotated_key_is_found_after_one_refetch(ids: dict[str, str]) -> None:
    old, new = SigningKey.es256(), SigningKey.es256()
    server = KeySetServer([old.public_jwk()])
    verifier = verifier_for(server, monotonic=Clock())
    assert isinstance(verifier.verify(old.sign(**ids)), VerifiedToken)

    server.keys = [new.public_jwk(), old.public_jwk()]

    assert isinstance(verifier.verify(new.sign(**ids)), VerifiedToken)
    assert server.fetches == 2


def test_the_key_set_is_kept_for_ten_minutes(ids: dict[str, str]) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    clock = Clock()
    verifier = verifier_for(server, monotonic=clock)

    for _ in range(3):
        assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)
        clock.advance(199)
    assert server.fetches == 1

    clock.advance(3)
    assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)
    assert server.fetches == 2


def test_a_symmetric_key_in_the_key_set_is_ignored(ids: dict[str, str], faker: Faker) -> None:
    published = SigningKey.es256()
    secret = faker.password(length=40)
    symmetric = {
        "kty": "oct",
        "kid": faker.uuid4(),
        "alg": "HS256",
        "k": base64.urlsafe_b64encode(secret.encode()).decode().rstrip("="),
    }
    server = KeySetServer([symmetric, published.public_jwk()])
    verifier = verifier_for(server)
    forged = jwt.encode(
        {**ids, "aud": "authenticated", "exp": 4_102_444_800},
        secret,
        algorithm="HS256",
        headers={"kid": symmetric["kid"]},
    )

    assert verifier.verify(forged) == TokenRefused("algorithm")
    assert isinstance(verifier.verify(published.sign(**ids)), VerifiedToken)


def test_a_header_algorithm_that_differs_from_the_published_key_is_refused(
    ids: dict[str, str],
) -> None:
    rsa_key = SigningKey.rs256()
    impostor = SigningKey("unused", "ES256", SigningKey.es256().private_key)
    server = KeySetServer([rsa_key.public_jwk()])
    token = impostor.sign(**ids, kid=rsa_key.kid)

    assert verifier_for(server).verify(token) == TokenRefused("algorithm")


def test_no_key_set_and_nothing_cached_refuses_the_token(ids: dict[str, str]) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    server.down = True

    assert verifier_for(server).verify(key.sign(**ids)) == TokenRefused("keys_unavailable")


def test_a_cached_key_set_still_verifies_while_the_key_set_is_down(ids: dict[str, str]) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    clock = Clock()
    verifier = verifier_for(server, monotonic=clock)
    assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)

    server.down = True
    clock.advance(601)

    assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)
    assert server.fetches == 2


def test_with_nothing_cached_the_next_request_tries_the_key_set_again(
    ids: dict[str, str],
) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    verifier = verifier_for(server, monotonic=Clock())
    server.down = True
    assert verifier.verify(key.sign(**ids)) == TokenRefused("keys_unavailable")

    server.down = False

    assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)
    assert server.fetches == 2


def _with_header(token: str, header: object) -> str:
    _, payload, signature = token.split(".")
    forged = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    return ".".join((forged, payload, signature))


@pytest.mark.parametrize("alg", [["ES256"], {"ES256": True}, 256, None])
def test_a_header_algorithm_that_is_not_text_is_refused(ids: dict[str, str], alg: object) -> None:
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    token = _with_header(key.sign(**ids), {"alg": alg, "kid": key.kid, "typ": "JWT"})

    assert verifier_for(server).verify(token) == TokenRefused("algorithm")
    assert server.fetches == 0


class _SlowKeySet(KeySetServer):
    def __call__(self, request):  # noqa: ANN001, ANN204
        time.sleep(0.2)
        return super().__call__(request)


@pytest.mark.parametrize("cached", [False, True], ids=["cold_start", "ten_minute_refresh"])
def test_requests_that_arrive_together_share_one_key_set_fetch(
    ids: dict[str, str], cached: bool
) -> None:
    key = SigningKey.es256()
    server = _SlowKeySet([key.public_jwk()])
    clock = Clock()
    verifier = verifier_for(server, monotonic=clock)
    if cached:
        assert isinstance(verifier.verify(key.sign(**ids)), VerifiedToken)
        clock.advance(601)
    tokens = [key.sign(**ids) for _ in range(8)]
    start = threading.Barrier(len(tokens))
    answers: list[object] = []

    def verify(token: str) -> None:
        start.wait()
        answers.append(verifier.verify(token))

    threads = [threading.Thread(target=verify, args=(token,)) for token in tokens]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(isinstance(answer, VerifiedToken) for answer in answers)
    assert server.fetches == (2 if cached else 1)
