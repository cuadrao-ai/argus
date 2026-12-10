"""Bounded, retryable revocation of a saved mailbox grant."""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import httpx

REVOKE_URL = "https://oauth2.googleapis.com/revoke"
TIMEOUT_SECONDS = 30.0
MAX_JSON_BYTES = 4 * 1024 * 1024
RETRYABLE = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 8.0


class GmailError(RuntimeError):
    def __init__(
        self, *, status: int | None, reason: str, reasons: frozenset[str] = frozenset()
    ) -> None:
        super().__init__(f"gmail {status}/{reason}")
        self.status = status
        self.reason = reason
        self.reasons = reasons | {reason}


class GmailClient:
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
                    raise GmailError(status=None, reason="unreachable") from None
                self._sleep(_backoff(attempt, None))
                continue
            if status in RETRYABLE and not last:
                self._sleep(_backoff(attempt, retry_after))
                continue
            if status != 200:
                raise _error(status, _json(body))
            return
        raise GmailError(status=None, reason="unreachable")  # pragma: no cover

    def _send(self, token: str) -> tuple[int, bytes, str | None]:
        with self._http.stream("POST", REVOKE_URL, data={"token": token}) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_JSON_BYTES:
                    raise GmailError(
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


def _error(status: int, payload: object) -> GmailError:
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
    return GmailError(status=status, reason=primary, reasons=frozenset(codes))
