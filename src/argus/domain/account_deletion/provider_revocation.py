"""Revoke a deleted person's saved provider grants from the captured ciphertext.

Connecting a mailbox or a bank is retired, but a grant saved back then stays
live at its provider until it is revoked. Account deletion owns that last call:
it opens the token the data step captured and ends the mailbox grant. A token
the provider no longer knows is ``already_revoked``. ``failed`` keeps the step
pending for a retry. ``unreadable`` means the token does not open under this
process's key, which the caller must not take as proof it never will. A saved
bank grant has no revoke call here, so it stays pending for the operator.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Literal, Protocol

import httpx
from loguru import logger

from argus.domain.ingestion.secrets import SecretBox, SecretUnreadable

Revocation = Literal[
    "revoked", "already_revoked", "failed", "not_applicable", "unreadable"
]

REVOKE_URL = "https://oauth2.googleapis.com/revoke"
TIMEOUT_SECONDS = 30.0
MAX_JSON_BYTES = 4 * 1024 * 1024
RETRYABLE = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 8.0


class MailGrantError(RuntimeError):
    def __init__(
        self, *, status: int | None, reason: str, reasons: frozenset[str] = frozenset()
    ) -> None:
        super().__init__(f"mail grant {status}/{reason}")
        self.status = status
        self.reason = reason
        self.reasons = reasons | {reason}


class MailGrantClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self._sleep = sleep
        self._attempts = max(1, max_attempts)
        self._http = httpx.Client(
            timeout=TIMEOUT_SECONDS, follow_redirects=False, transport=transport
        )

    def close(self) -> None:
        self._http.close()

    def revoke(self, token: str) -> None:
        attempts = self._attempts
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                status, body, retry_after = self._send(token)
            except httpx.HTTPError:
                if last:
                    raise MailGrantError(status=None, reason="unreachable") from None
                self._sleep(_backoff(attempt, None))
                continue
            if status in RETRYABLE and not last:
                self._sleep(_backoff(attempt, retry_after))
                continue
            if status != 200:
                raise _error(status, _json(body))
            return
        raise MailGrantError(status=None, reason="unreachable")  # pragma: no cover

    def _send(self, token: str) -> tuple[int, bytes, str | None]:
        with self._http.stream("POST", REVOKE_URL, data={"token": token}) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_JSON_BYTES:
                    raise MailGrantError(
                        status=response.status_code, reason="response_too_large"
                    )
            return response.status_code, bytes(body), response.headers.get("Retry-After")


def _backoff(attempt: int, retry_after: str | None) -> float:
    if retry_after is not None:
        try:
            return max(0.0, min(float(retry_after), MAX_RETRY_AFTER_SECONDS))
        except ValueError:
            pass
    return min(0.5 * (2**attempt), MAX_RETRY_AFTER_SECONDS)


def _json(body: bytes) -> object:
    try:
        return json.loads(body) if body else None
    except ValueError:
        return None


def _code(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    cleaned = "".join(ch for ch in value if ch.isascii() and (ch.isalnum() or ch == "_"))
    return cleaned[:64] or None


def _error(status: int, payload: object) -> MailGrantError:
    reasons: list[str] = []
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, str):
            # OAuth endpoints: {"error": "invalid_grant", ...}
            reasons.append(error)
        elif isinstance(error, dict):
            for item in error.get("details") or ():
                if isinstance(item, dict):
                    reasons.append(item.get("reason"))
            for item in error.get("errors") or ():
                if isinstance(item, dict):
                    reasons.append(item.get("reason"))
            reasons.append(error.get("status"))
    codes = [code for code in (_code(r) for r in reasons) if code]
    primary = codes[0] if codes else f"http_{status}"
    return MailGrantError(status=status, reason=primary, reasons=frozenset(codes))


MAIL = "gmail"
_ALREADY_GONE = frozenset({"invalid_token", "invalid_grant"})


class MailGrant(Protocol):
    def revoke(self, token: str) -> None: ...


class ProviderRevocation:
    """The deletion service's ``ProviderRevoker``. No token is ever logged."""

    def __init__(self, box: SecretBox | None, mail: MailGrant) -> None:
        self._box = box
        self._mail = mail

    def revoke_for_deletion(
        self,
        *,
        source: str,
        connection_id: str,
        external_ref: str,
        envelope: bytes | None,
    ) -> Revocation:
        if envelope is None:
            return "not_applicable"
        if source != MAIL or self._box is None:
            return "failed"
        try:
            token = self._box.open(envelope, source=source, connection_id=connection_id)
        except SecretUnreadable:
            return "unreadable"
        try:
            if not token:
                raise MailGrantError(status=None, reason="no_readable_token")
            self._mail.revoke(token)
        except MailGrantError as exc:
            if exc.status == 400 and _ALREADY_GONE & exc.reasons:
                return "already_revoked"
            logger.warning(
                "Deletion revocation failed; the credential stays pending",
                source=source,
                failure_mode=exc.reason,
            )
            return "failed"
        except Exception as exc:
            logger.warning(
                "Deletion revocation failed; the credential stays pending",
                source=source,
                failure_mode=type(exc).__name__,
            )
            return "failed"
        return "revoked"
