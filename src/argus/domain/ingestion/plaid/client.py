"""Remove an existing bank grant without exposing its credential."""

from __future__ import annotations

import httpx

from argus.domain.ingestion.plaid.config import API_VERSION, PlaidConfig

TIMEOUT_SECONDS = 30.0
UNREACHABLE = "PROVIDER_UNREACHABLE"
MALFORMED = "MALFORMED_RESPONSE"


class PlaidError(RuntimeError):
    def __init__(
        self, *, error_type: str, error_code: str, status: int | None = None
    ) -> None:
        super().__init__(f"plaid {error_type}/{error_code}")
        self.error_type = error_type
        self.error_code = error_code
        self.status = status


class PlaidClient:
    def __init__(
        self, config: PlaidConfig, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.config = config
        self._http = httpx.Client(
            base_url=config.base_url,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def item_remove(self, access_token: str) -> None:
        headers = {"Plaid-Version": API_VERSION, **self.config.auth_headers()}
        try:
            response = self._http.post(
                "/item/remove", json={"access_token": access_token}, headers=headers
            )
        except httpx.HTTPError:
            raise PlaidError(error_type="TRANSPORT", error_code=UNREACHABLE) from None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code != 200 or not isinstance(payload, dict):
            raise _error(response.status_code, payload)


def is_transient(exc: PlaidError) -> bool:
    """Worth retrying later: unreachable, rate limited (429) or a Plaid 5xx."""

    status = exc.status or 0
    return (
        exc.error_code == UNREACHABLE
        or exc.error_type == "RATE_LIMIT_EXCEEDED"
        or status == 429
        or status >= 500
    )


def _error(status: int, payload: object) -> PlaidError:
    error_type = "API_ERROR"
    error_code = MALFORMED if status == 200 else f"HTTP_{status}"
    if isinstance(payload, dict):
        if isinstance(payload.get("error_type"), str):
            error_type = payload["error_type"]
        if isinstance(payload.get("error_code"), str):
            error_code = payload["error_code"]
    return PlaidError(error_type=error_type, error_code=error_code, status=status)
