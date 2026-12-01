"""Test signing keys and a key-set server for the local token check."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from argus.api.access_tokens import AccessTokenVerifier
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ISSUER = "https://proyecto.example.test/auth/v1"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"


@dataclass(frozen=True)
class SigningKey:
    kid: str
    algorithm: str
    private_key: Any = field(repr=False)

    @classmethod
    def es256(cls) -> SigningKey:
        return cls(str(uuid.uuid4()), "ES256", ec.generate_private_key(ec.SECP256R1()))

    @classmethod
    def rs256(cls) -> SigningKey:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return cls(str(uuid.uuid4()), "RS256", key)

    def public_jwk(self) -> dict[str, Any]:
        algorithm = jwt.get_algorithm_by_name(self.algorithm)
        jwk = algorithm.to_jwk(self.private_key.public_key(), as_dict=True)
        return {**jwk, "kid": self.kid, "alg": self.algorithm, "use": "sig"}

    def sign(
        self,
        *,
        sub: str,
        session_id: str,
        issuer: str = ISSUER,
        audience: str = "authenticated",
        expires_in: int = 600,
        drop: Iterable[str] = (),
        kid: str | None = None,
    ) -> str:
        claims: dict[str, Any] = {
            "sub": sub,
            "session_id": session_id,
            "iss": issuer,
            "aud": audience,
            "role": "authenticated",
            "exp": int(time.time()) + expires_in,
        }
        for name in drop:
            claims.pop(name)
        return jwt.encode(
            claims,
            self.private_key,
            algorithm=self.algorithm,
            headers={"kid": kid or self.kid},
        )


class KeySetServer:
    """Serves a key set at the JWKS URL and refuses every other URL."""

    def __init__(self, keys: list[dict[str, Any]], *, jwks_url: str = JWKS_URL) -> None:
        self.keys = keys
        self.jwks_url = jwks_url
        self.fetches = 0
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) != self.jwks_url:
            raise AssertionError(f"Unexpected sign-in call: {request.method} {request.url}")
        self.fetches += 1
        if self.down:
            return httpx.Response(503)
        return httpx.Response(200, json={"keys": self.keys})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def verifier_for(
    server: KeySetServer,
    *,
    issuer: str = ISSUER,
    monotonic: Callable[[], float] = time.monotonic,
) -> AccessTokenVerifier:
    return AccessTokenVerifier(issuer, http=server.client(), monotonic=monotonic)
