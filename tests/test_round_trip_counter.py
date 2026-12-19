"""The round-trip counter reads the frontend messages, so the count does not
depend on how their bytes are cut on the wire."""

from __future__ import annotations

import pytest

from tests.round_trip_support import _Asked


def _message(kind: bytes, body: bytes = b"") -> bytes:
    return kind + (len(body) + 4).to_bytes(4, "big") + body


STARTUP = (8).to_bytes(4, "big") + (3 << 16).to_bytes(4, "big")
STATEMENT = _message(b"P", b"\0select 1\0\0\0") + _message(b"B") + _message(b"E")
STREAMS = {
    "simple query": (_message(b"Q", b"select 1\0"), 1),
    "one statement and its sync": (STATEMENT + _message(b"S"), 1),
    "three statements read together": (STATEMENT * 3 + _message(b"H"), 1),
    "a flush with nothing to answer": (STATEMENT + _message(b"S") + _message(b"H"), 1),
    "a read, then the end of the pipeline": (
        STATEMENT + _message(b"H") + STATEMENT + _message(b"S"),
        2,
    ),
}


@pytest.mark.parametrize("name", STREAMS)
@pytest.mark.parametrize("cut", [1, 3, 7, 4096])
def test_the_count_does_not_depend_on_how_the_bytes_arrive(name: str, cut: int) -> None:
    sent, expected = STREAMS[name]
    stream, asked = STARTUP + sent, _Asked()

    found = sum(asked.count(stream[at : at + cut]) for at in range(0, len(stream), cut))

    assert found == expected
