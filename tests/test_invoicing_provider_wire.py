"""One real HTTPS exchange, with a server on this machine that can drop the line."""

from __future__ import annotations

import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import suppress
from types import SimpleNamespace

import pytest
from argus.domain.business.invoicing import _provider_wire
from argus.domain.business.invoicing._provider_records import provider_error
from argus.domain.business.invoicing.config import ProviderAccess
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from pydantic import SecretStr

from tests.fiscal_wire_support import TEST_ORIGIN, TEST_STORAGE
from tests.invoice_issuance_support import KEY, SIGNER

BODY = b'{"errors":[{"code":"AP3001"}]}'
HEAD = b"HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\n"
REFUSALS = {
    "with a length": HEAD + b"Content-Length: %d\r\n\r\n%s" % (len(BODY), BODY),
    "in chunks": HEAD
    + b"Transfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n" % (len(BODY), BODY),
}
Says = Callable[..., tuple[str, bool]]


@pytest.fixture
def says(monkeypatch, tmp_path) -> Iterator[Says]:
    """What we make of an answer after which the server drops the line. With
    ``goodbye`` it closes the line as TLS wants."""
    identity = tmp_path / "server.pem"
    identity.write_bytes(
        SIGNER.public_bytes(Encoding.PEM)
        + KEY.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(identity)
    connect = socket.create_connection

    class AnyServer(ssl.SSLContext):
        def load_default_certs(self) -> None:
            self.check_hostname, self.verify_mode = False, ssl.CERT_NONE

    monkeypatch.setattr(
        _provider_wire,
        "ssl",
        SimpleNamespace(
            SSLContext=AnyServer, PROTOCOL_TLS_CLIENT=ssl.PROTOCOL_TLS_CLIENT
        ),
    )
    transport = _provider_wire.HttpsTransport(
        ProviderAccess(TEST_ORIGIN, TEST_STORAGE, SecretStr("fake"))
    )

    def serve(sent: bytes, goodbye: bool) -> None:
        line = server.wrap_socket(listener.accept()[0], server_side=True)
        line.recv(65536)
        line.sendall(sent)
        if goodbye:
            line.settimeout(0.01)
            with suppress(OSError):
                line.unwrap()
        socket.socket(fileno=line.detach()).close()

    def exchange(sent: bytes, *, goodbye: bool = False) -> tuple[str, bool]:
        thread = threading.Thread(target=serve, args=(sent, goodbye), daemon=True)
        thread.start()
        try:
            status, _, body = transport._request("GET", TEST_ORIGIN + "/x", None, True)
            error = provider_error(status, body)
        except FiscalProviderError as failure:
            error = failure
        thread.join(5)
        return error.code, error.no_document

    with socket.create_server(("127.0.0.1", 0)) as listener:
        address = listener.getsockname()
        monkeypatch.setattr(
            _provider_wire,
            "socket",
            SimpleNamespace(
                getaddrinfo=lambda *_, **__: [(None, None, None, None, ("8.8.8.8", 443))],
                create_connection=lambda *_, **__: connect(address, timeout=5),
                SOCK_STREAM=socket.SOCK_STREAM,
            ),
        )
        yield exchange


@pytest.mark.parametrize("refusal", REFUSALS.values(), ids=REFUSALS)
def test_a_refusal_counts_only_when_all_of_it_arrived(says, refusal):
    """The part that is lost can hold the code that makes the refusal unsure."""
    assert says(refusal) == ("number_already_used", True)
    sure = [end for end in range(len(refusal)) if says(refusal[:end])[1]]
    assert not sure


def test_an_answer_shorter_than_it_says_is_unsure_after_a_goodbye_too(says):
    refusal = REFUSALS["with a length"]
    assert says(refusal, goodbye=True) == ("number_already_used", True)
    assert says(refusal[:-1], goodbye=True) == ("transport_uncertain", False)
