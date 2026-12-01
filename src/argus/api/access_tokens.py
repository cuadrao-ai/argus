"""Checks a sign-in token locally against the project's published key set.

Only the key set is fetched. The token's header algorithm must match the
algorithm of the published key it names, and only ES256 and RS256 keys are
used, so a symmetric or unsigned token never reaches a key lookup.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, NewType
from uuid import UUID

import httpx
import jwt
from loguru import logger

UserId = NewType("UserId", UUID)
SessionId = NewType("SessionId", UUID)

AUDIENCE = "authenticated"
EXPIRY_LEEWAY_SECONDS = 30
KEY_SET_TTL_SECONDS = 600
REFETCH_COOLDOWN_SECONDS = 30
_FETCH_TIMEOUT_SECONDS = 3.0
_REQUIRED_CLAIMS = ("exp", "sub", "session_id")
# The published key decides the algorithm: (kty, crv) -> algorithm.
_ALGORITHM_BY_KEY_TYPE = {("EC", "P-256"): "ES256", ("RSA", None): "RS256"}
_ASYMMETRIC_ALGORITHMS = frozenset(_ALGORITHM_BY_KEY_TYPE.values())

RefusalReason = Literal[
    "malformed",
    "algorithm",
    "keys_unavailable",
    "unknown_key",
    "signature",
    "expired",
    "issuer",
    "audience",
    "claims",
]


@dataclass(frozen=True)
class VerifiedToken:
    user_id: UserId
    session_id: SessionId


@dataclass(frozen=True)
class TokenRefused:
    reason: RefusalReason


@dataclass(frozen=True)
class _PublishedKey:
    algorithm: str
    key: Any


class AccessTokenVerifier:
    def __init__(
        self,
        issuer: str,
        *,
        http: httpx.Client | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.issuer = issuer
        self.jwks_url = f"{issuer}/.well-known/jwks.json"
        self._http = http or httpx.Client(timeout=_FETCH_TIMEOUT_SECONDS)
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._keys: dict[str, _PublishedKey] = {}
        self._fetched_at: float | None = None
        self._quiet_until: float | None = None
        self._attempts = 0

    def verify(self, token: str) -> VerifiedToken | TokenRefused:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            return TokenRefused("malformed")
        algorithm = header.get("alg")
        if not isinstance(algorithm, str) or algorithm not in _ASYMMETRIC_ALGORITHMS:
            return TokenRefused("algorithm")
        published = self._published_key(str(header.get("kid") or ""))
        if isinstance(published, TokenRefused):
            return published
        if published.algorithm != algorithm:
            return TokenRefused("algorithm")
        try:
            claims = jwt.decode(
                token,
                published.key,
                algorithms=[published.algorithm],
                audience=AUDIENCE,
                issuer=self.issuer,
                leeway=EXPIRY_LEEWAY_SECONDS,
                options={"require": list(_REQUIRED_CLAIMS)},
            )
        except jwt.ExpiredSignatureError:
            return TokenRefused("expired")
        except jwt.InvalidIssuerError:
            return TokenRefused("issuer")
        except jwt.InvalidAudienceError:
            return TokenRefused("audience")
        except jwt.MissingRequiredClaimError:
            return TokenRefused("claims")
        except jwt.PyJWTError:
            return TokenRefused("signature")
        try:
            return VerifiedToken(
                UserId(UUID(str(claims["sub"]))), SessionId(UUID(str(claims["session_id"])))
            )
        except ValueError:
            return TokenRefused("claims")

    def _published_key(self, kid: str) -> _PublishedKey | TokenRefused:
        seen = self._attempts
        cached = self._keys.get(kid)
        if cached is not None and not self._stale():
            return cached
        # A stale key still verifies while another request refreshes the set.
        if not self._lock.acquire(blocking=cached is None):
            return cached
        try:
            # A fetch that ended while this request waited answers for it too.
            if self._attempts == seen and self._may_fetch():
                self._fetch(unknown_kid=cached is None and self._fetched_at is not None)
            key = self._keys.get(kid)
        finally:
            self._lock.release()
        if key is not None:
            return key
        return TokenRefused("keys_unavailable" if self._fetched_at is None else "unknown_key")

    def _stale(self) -> bool:
        return (
            self._fetched_at is None
            or self._monotonic() - self._fetched_at >= KEY_SET_TTL_SECONDS
        )

    def _may_fetch(self) -> bool:
        # With nothing cached, every request may try: refusing is the only
        # other answer. Otherwise a refetch for an unknown key or after a
        # failed fetch waits out the cooldown.
        return (
            self._fetched_at is None
            or self._quiet_until is None
            or self._monotonic() >= self._quiet_until
        )

    def _fetch(self, *, unknown_kid: bool) -> None:
        started = self._monotonic()
        try:
            response = self._http.get(self.jwks_url)
            response.raise_for_status()
            published = response.json().get("keys")
            self._keys = {
                str(jwk["kid"]): key
                for jwk in published or []
                if isinstance(jwk, dict) and (key := _usable_key(jwk)) is not None
            }
            self._fetched_at = started
            self._quiet_until = started + REFETCH_COOLDOWN_SECONDS if unknown_kid else None
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as exc:
            # A cached key set stays in use until a fetch succeeds.
            logger.warning("Sign-in key set fetch failed: {}", type(exc).__name__)
            self._quiet_until = started + REFETCH_COOLDOWN_SECONDS
        finally:
            # Counted only once the keys are in place, so a waiting request
            # never fetches again for a fetch that already ended.
            self._attempts += 1


def _usable_key(jwk: dict[str, Any]) -> _PublishedKey | None:
    kty = jwk.get("kty")
    algorithm = _ALGORITHM_BY_KEY_TYPE.get((kty, jwk.get("crv") if kty == "EC" else None))
    if (
        algorithm is None
        or not jwk.get("kid")
        or jwk.get("alg", algorithm) != algorithm
        or jwk.get("use", "sig") != "sig"
    ):
        return None
    try:
        return _PublishedKey(algorithm, jwt.PyJWK(jwk, algorithm).key)
    except (jwt.PyJWTError, ValueError):
        return None
