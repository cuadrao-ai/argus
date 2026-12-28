"""The meter reads the database's wire protocol right however the bytes of a
connection's two streams arrive: which statement each answer is for, its rows,
the bytes of their values and every byte the database sent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.read_size_support import Counted, Read, Talk, shape

#: Bytes that arrive at once: one, a few that split every header, and all.
CHUNKS = (1, 7, 65536)
LOOKUP = "select name, note from things where id = $1"
OTHERS = "select name from things where owner = $1"


def message(kind: bytes, body: bytes = b"") -> bytes:
    return kind + (len(body) + 4).to_bytes(4, "big") + body


def row(*values: bytes | None) -> bytes:
    body = len(values).to_bytes(2, "big")
    for value in values:
        body += b"\xff" * 4 if value is None else len(value).to_bytes(4, "big") + value
    return message(b"D", body)


def parse(statement: str, name: bytes = b"") -> bytes:
    return message(b"P", name + b"\0" + statement.encode() + b"\0" + bytes(2))


def run(name: bytes = b"") -> bytes:
    """Bind, describe and execute a parsed statement."""

    return (
        message(b"B", b"\0" + name + b"\0" + bytes(6))
        + message(b"D", b"P\0")
        + message(b"E", b"\0" + bytes(4))
    )


def done(tag: str) -> bytes:
    return message(b"C", tag.encode() + b"\0")


def unnamed(code: int, body: bytes = b"") -> bytes:
    """A message from before the startup, which has no type byte."""

    return (len(body) + 8).to_bytes(4, "big") + code.to_bytes(4, "big") + body


SYNC, READY = message(b"S"), message(b"Z", b"I")
PARSED, BOUND, DESCRIBED = message(b"1"), message(b"2"), message(b"T", bytes(40))
#: A refused request to encrypt, then the startup and the database's welcome.
OPENING = (
    unnamed(80877103) + unnamed(3 << 16, b"user\0alice\0\0"),
    b"N" + message(b"R", bytes(4)) + message(b"S", b"server_version\x0017.0\0")
    + message(b"K", bytes(8)) + READY,
)


def heard(chunk: int, *turns: tuple[bytes, bytes]) -> Read:
    """What the meter counts for a connection whose turns, each what the app
    asked and what the database answered, arrive ``chunk`` bytes at a time."""

    hop = SimpleNamespace(read=Read())
    talk = Talk(hop)
    for asked, answered in (OPENING, *turns):
        for stream, hear in ((asked, talk.asked), (answered, talk.answered)):
            for at in range(0, len(stream), chunk):
                hear(stream[at : at + chunk])
    return hop.read


@pytest.mark.parametrize("chunk", CHUNKS)
def test_a_statement_counts_its_rows_and_the_bytes_of_their_values(chunk: int) -> None:
    answer = PARSED + BOUND + DESCRIBED + 3 * row(b"x" * 1000, None) + done("SELECT 3")
    read = heard(chunk, (parse(LOOKUP) + run() + SYNC, answer + READY))
    assert (read.counts, read.wire, read.opened) == ((1, 3, 3000), len(answer + READY), 1)
    assert read.by_statement == {
        shape(LOOKUP): Counted(1, 3, 3000, len(answer)),
        "": Counted(wire=len(READY)),
    }


@pytest.mark.parametrize("chunk", CHUNKS)
def test_each_answer_goes_to_the_statement_it_is_for(chunk: int) -> None:
    one = PARSED + BOUND + DESCRIBED + row(b"ab") + done("SELECT 1")
    two = PARSED + BOUND + DESCRIBED + 2 * row(b"cde") + done("SELECT 2")
    block = done("BEGIN") + DESCRIBED + row(b"1") + done("SELECT 1")
    again = BOUND + DESCRIBED + row(b"wxyz") + done("SELECT 1")
    read = heard(
        chunk,
        (parse(LOOKUP) + run() + parse(OTHERS) + run() + SYNC, one + two + READY),
        (message(b"Q", b"begin; select 1\0"), block + READY),
        (parse(LOOKUP, b"kept") + SYNC, PARSED + READY),
        (run(b"kept") + SYNC, again + READY),
        (run(b"kept") + SYNC, again + READY),
    )
    assert read.counts == (6, 6, 2 + 6 + 1 + 8)
    assert read.by_statement == {
        shape(LOOKUP): Counted(3, 3, 10, len(one) + 2 * len(again)),
        shape(OTHERS): Counted(1, 2, 6, len(two)),
        # A simple query is its own sync, so the ready after it is its own.
        "begin; select 1": Counted(2, 1, 1, len(block + READY)),
        "": Counted(wire=len(PARSED) + 4 * len(READY)),
    }


@pytest.mark.parametrize("chunk", CHUNKS)
def test_a_refused_statement_takes_the_ones_the_database_skips_with_it(chunk: int) -> None:
    refused = PARSED + BOUND + message(b"E", b"SERROR\0\0")
    kept = PARSED + BOUND + DESCRIBED + row(b"ab") + done("SELECT 1")
    read = heard(
        chunk,
        (parse(LOOKUP) + run() + parse(OTHERS) + run() + SYNC, refused + READY),
        (parse(OTHERS) + run() + SYNC, kept + READY),
    )
    assert read.by_statement == {
        shape(LOOKUP): Counted(1, 0, 0, len(refused)),
        shape(OTHERS): Counted(1, 1, 2, len(kept)),
        "": Counted(wire=2 * len(READY)),
    }


@pytest.mark.parametrize("chunk", CHUNKS)
def test_opening_a_connection_adds_no_bytes(chunk: int) -> None:
    read = heard(chunk)
    assert (read.counts, read.wire, read.opened) == ((0, 0, 0), 0, 1)


def test_a_stream_that_is_not_the_protocol_is_refused() -> None:
    talk = Talk(SimpleNamespace(read=Read()))
    with pytest.raises(ValueError, match="lost its place"):
        talk.answered(b"\x16\x03\x01\x02\x00")


def test_a_statement_has_one_shape_for_the_cursor_and_the_wire() -> None:
    given = "select name\n  from things where id = %s and owner = %(owner)s and note like '5%%'"
    sent = "select name from things where id = $1 and owner = $2 and note like '5%'"
    assert shape(given) == shape(sent) == "select name from things where id = ? and owner = ? and note like '5%'"
