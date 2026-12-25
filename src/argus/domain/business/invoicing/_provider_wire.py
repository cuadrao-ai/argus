"""One bounded HTTPS exchange. No proxy, redirect, retry or HTTP logging."""

from __future__ import annotations

import asyncio
import http.client
import ipaddress
import json
import socket
import ssl
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlsplit

from .config import ProviderAccess

MAX_BODY = 8 * 1024 * 1024


class FiscalProviderError(Exception):
    """Only stable, application-owned codes cross the provider boundary.

    ``no_document`` is true only when the service surely made nothing: the
    request never left, or the service refused it."""

    def __init__(self, code: str, *, no_document: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.no_document = no_document


class Transport(Protocol):
    origin: str
    storage: str

    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | None = None,
        authenticated: bool = True,
    ) -> tuple[int, str, bytes]: ...


class HttpsTransport:
    def __init__(self, access: ProviderAccess) -> None:
        self.origin, self.storage = access.origin, access.storage
        self._token = access.token

    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | None = None,
        authenticated: bool = True,
    ) -> tuple[int, str, bytes]:
        return await asyncio.to_thread(
            self._request, method, url, json_body, authenticated
        )

    def _request(
        self, method: str, url: str, payload: dict | None, authenticated: bool
    ) -> tuple[int, str, bytes]:
        parts = urlsplit(url)
        if not (
            (
                authenticated
                and url.startswith(self.origin + "/")
                and method in {"GET", "PATCH", "POST"}
            )
            or (
                not authenticated
                and method == "GET"
                and url.startswith("https://" + self.storage + "/")
            )
        ):
            raise FiscalProviderError("destination_denied", no_document=True)
        host = parts.hostname
        if (
            not host
            or parts.fragment
            or parts.username is not None
            or parts.password is not None
        ):
            raise FiscalProviderError("destination_denied", no_document=True)
        headers = {
            "Accept-Encoding": "identity",
            "Accept": "application/json" if authenticated else "*/*",
        }
        raw = None
        if authenticated:
            headers["Authorization"] = "Bearer " + self._token.get_secret_value()
        if payload is not None:
            raw = json.dumps(
                payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
            if len(raw) > MAX_BODY:
                raise FiscalProviderError("request_too_large", no_document=True)
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPSConnection(host, port=443, timeout=15)
        contacted = False
        try:
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not addresses or any(
                not ipaddress.ip_address(item[4][0]).is_global for item in addresses
            ):
                raise FiscalProviderError("destination_denied", no_document=True)
            # The vetted address serves this exchange. TLS still verifies the DNS name.
            addr = addresses[0][4][0]
            tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls_context.load_default_certs()
            with socket.create_connection((addr, 443), timeout=5) as sock:
                # A saved file without a length ends with the line. Only this tells its
                # end from a cut.
                with tls_context.wrap_socket(
                    sock, server_hostname=host, suppress_ragged_eofs=False
                ) as tls:
                    tls.settimeout(15)
                    connection.sock = tls
                    path = parts.path + ("?" + parts.query if parts.query else "")
                    contacted = True
                    connection.request(method, path, raw, headers)
                    # The socket stays ours when the peer sends Connection: close.
                    response = http.client.HTTPResponse(tls, method=method)
                    response.begin()
                    length = response.getheader("Content-Length")
                    if length and (not length.isdecimal() or int(length) > MAX_BODY):
                        raise FiscalProviderError("response_too_large")
                    deadline = monotonic() + 20
                    body = bytearray()
                    while True:
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            raise TimeoutError()
                        tls.settimeout(remaining)
                        chunk = response.read1(min(MAX_BODY + 1 - len(body), 65536))
                        if not chunk:
                            break
                        body.extend(chunk)
                        if len(body) > MAX_BODY:
                            raise FiscalProviderError("response_too_large")
                    # The lost part of a refusal can hold the code that makes it unsure,
                    # so a refusal counts only when it says where it ends.
                    endless = response.length is None and not response.chunked
                    if response.length or (response.status >= 400 and endless):
                        raise http.client.IncompleteRead(b"", response.length)
                    return (
                        response.status,
                        response.getheader("Content-Type", "").split(";")[0].lower(),
                        bytes(body),
                    )
        except (OSError, http.client.HTTPException, ValueError):
            if contacted:
                raise FiscalProviderError("transport_uncertain") from None
            raise FiscalProviderError("service_unreachable", no_document=True) from None
        finally:
            connection.close()


def read_json(raw: bytes) -> Any:
    if len(raw) > MAX_BODY:
        raise FiscalProviderError("response_too_large")
    try:
        return json.loads(raw)
    except (UnicodeError, ValueError, RecursionError):
        raise FiscalProviderError("invalid_provider_response") from None
