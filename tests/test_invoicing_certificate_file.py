"""An uploaded certificate file says itself when it ends. A process of its own opens
it, under a limit, and nothing else of the file leaves that process."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from signal import SIGKILL, SIGXCPU
from uuid import UUID, uuid4

import pytest
from argus.domain import clock
from argus.domain.business.invoicing import certificate_file
from argus.domain.business.invoicing.store import InvoiceError
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, pkcs12
from loguru import logger
from pydantic import SecretStr

from tests.ecf_signing_support import fake_certificate, fake_key
from tests.invoice_issuance_support import KEY

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)
DAY = timedelta(days=1)
LAST = datetime(2099, 12, 31, 12, tzinfo=timezone.utc)
PASSWORD = "contraseña-1"
OTHER_KEY = fake_key()
PBES = pkcs12.PBES

#: How a file names its encryption inside itself.
AES_256 = bytes.fromhex("60864801650304012a")
TRIPLE_DES = bytes.fromhex("2a864886f70d010c0103")
RC2_40 = bytes.fromhex("2a864886f70d010c0106")

#: What older tools export: a made-up key, with a SHA-1 check. Our library reads
#: this encryption and cannot write it, so the command line tool made it, with
#: pkcs12 -export -legacy -certpbe PBE-SHA1-RC2-40 -keypbe PBE-SHA1-3DES -macalg sha1
OLD_FILE = base64.b64decode(
    """
MIIDYgIBAzCCAyAGCSqGSIb3DQEHAaCCAxEEggMNMIIDCTCCAf8GCSqGSIb3DQEHBqCCAfAwggHsAgEAMIIB5Q
YJKoZIhvcNAQcBMBwGCiqGSIb3DQEMAQYwDgQIGLVXCvhBl00CAggAgIIBuHRdcN1VkySNUmlEIR4z0qH8acVO
DtuXh0wrrTyztwOXoA/LcqgYtYHOExNF1jX2q7TYu56dyxBMyONBTIoZKxsdWg81BbtOrNkShqUPfyvBxcwveP
SkH33OUYKbov5/U/Skp9/mNOm6IKndL8268J7xszKqpMN6BHCbSgofh6rU3iAjgT5o3LQwHuBnvUnsLaIbG7CL
shQ22LYh7tR9lzXBqTA6qgTOKEpEd9ZIgtjQ//YdLMQUm3h9ppOjv9QFvz9sweJYHgm8ET37kBL08DO1eFvd3t
BKw0ebnB3QVQzfT7ArdUyesKVp0+it0LWR2D0qnjKgY6vO4Me9D+7gwPQhSYvKr74YjCTbqivpU2rYiijWSH2U
IvtVSCdVAnJLB9g7gpcKnWnjP5Ny/HOhAJTWviIKhc520ieLT13/AHirkt9zyr1mmZBL1hvirImys1i1cmW+G9
D8qudv7fTUgFYesxzum4Kpu3LMHO2jVE19fNT61Rum1w4eBhHzLtK/XkZ+bujpypOeuDSRvzZS8XDBx3+ZGj9v
cnE83IUjrJrnkBlQ8/kRF/OsY90BYc34/7VDHDU3z8AxMIIBAgYJKoZIhvcNAQcBoIH0BIHxMIHuMIHrBgsqhk
iG9w0BDAoBAqCBtDCBsTAcBgoqhkiG9w0BDAEDMA4ECBPm2bb+XaVkAgIIAASBkAWXekimKLsONMmbuOZiMmkg
JM7lmyz4Nm9x6qSL76cpJMjWdAGEJPCBI1vdWe64vlxktbM2bvLiZYBp6AIFC5PigsSoBU/amFVC4wIDClqen9
Cyd49M2I0j4DB4+3q/uFeSfHbD16MPGXDJ21pt7jan+FKN4Yi/ZELZzo96hLtyR1XvFehbvrXASEX6pi0YrDEl
MCMGCSqGSIb3DQEJFTEWBBSrxPWjVlt2tmi+y205D+lkeje04jA5MCEwCQYFKw4DAhoFAAQUTUbuNfr4ZUstVB
nNTdeHikKP9q0EEAeXJwbJfOfTmTC06AFyGjECAggA
"""
)


def signer(starts: datetime = NOW - DAY, ends: datetime = LAST) -> x509.Certificate:
    return fake_certificate(KEY, not_before=starts, not_after=ends)


def ends_in(year: bytes) -> x509.Certificate:
    """The first second of a year that a certificate can say, and not a date of ours."""
    raw = signer().public_bytes(Encoding.DER)
    odd = raw.replace(b"20991231120000Z", year + b"0101000000Z")
    return x509.load_der_x509_certificate(odd)


def file(
    certificate: x509.Certificate | None,
    *,
    key=KEY,
    password: str = PASSWORD,
    encryption=PBES.PBESv2SHA256AndAES256CBC,
    check=hashes.SHA256,
    issuers=None,
) -> bytes:
    locked = (
        PrivateFormat.PKCS12.encryption_builder()
        .kdf_rounds(2048)
        .key_cert_algorithm(encryption)
        .hmac_hash(check())
        .build(password.encode())
    )
    return pkcs12.serialize_key_and_certificates(None, key, certificate, issuers, locked)


def der(tag: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return bytes((tag, len(body))) + body


def asks_for(rounds: int) -> bytes:
    """77 bytes whose password check takes this many hash rounds."""
    data, sha1 = (
        bytes.fromhex("06092a864886f70d010701"),
        bytes.fromhex("06052b0e03021a0500"),
    )
    content = der(0x30, data, der(0xA0, der(0x04, b"\x30\x00")))
    digest = der(0x30, der(0x30, sha1), der(0x04, bytes(20)))
    number = der(0x02, rounds.to_bytes(4, "big"))
    check = der(0x30, digest, der(0x04, bytes(8)), number)
    return der(0x30, b"\x02\x01\x03", content, check)


GOOD = file(signer())
#: About a minute of work, and more on a small server.
HOSTILE = asks_for(2**31 - 1)


async def expiry(
    raw: bytes, password: str = PASSWORD, person: UUID | None = None
) -> date:
    return await certificate_file.certificate_expiry(
        raw, SecretStr(password), person or uuid4()
    )


async def refusal(raw: bytes, person: UUID | None = None) -> tuple[str, str]:
    with pytest.raises(InvoiceError) as refused:
        await expiry(raw, person=person)
    return refused.value.result.outcome, refused.value.code


@pytest.fixture
def children(monkeypatch) -> list[tuple]:
    """Each process that was started, and how."""
    started, start = [], asyncio.create_subprocess_exec

    async def record(*command, **settings):
        process = await start(*command, **settings)
        started.append((process, command, settings))
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
    return started


@pytest.fixture
def logs() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda line: lines.append(str(line)), level=0)
    yield lines
    logger.remove(sink)


KINDS = {
    "AES-256": (GOOD, {AES_256}),
    "3DES with SHA-1": (
        file(
            signer(),
            encryption=PBES.PBESv1SHA1And3KeyTripleDESCBC,
            check=hashes.SHA1,
        ),
        {TRIPLE_DES},
    ),
    "RC2-40 and 3DES with SHA-1": (OLD_FILE, {RC2_40, TRIPLE_DES}),
}


@pytest.mark.parametrize(("raw", "encryption"), KINDS.values(), ids=KINDS)
async def test_modern_and_old_files_say_when_they_end(raw, encryption):
    assert {kind for kind in (AES_256, TRIPLE_DES, RC2_40) if kind in raw} == encryption
    assert await expiry(raw) == LAST.date()
    with pytest.raises(InvoiceError, match="certificate_password"):
        await expiry(raw, "otra")


async def test_the_day_is_the_one_in_santo_domingo_and_of_the_certificate_that_signs():
    issuer = fake_certificate(OTHER_KEY, not_after=LAST)
    signs = signer(ends=datetime(2098, 1, 1, 3, 59, tzinfo=timezone.utc))
    assert await expiry(file(signs, issuers=[issuer])) == date(2097, 12, 31)


async def test_a_certificate_does_not_count_on_its_last_day(monkeypatch):
    """It can end at any hour of that day, which is the one in Santo Domingo."""
    noon = datetime(2098, 6, 15, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "new_york_now", lambda: noon)
    midnight = noon + timedelta(hours=12)
    today = file(signer(ends=midnight - timedelta(seconds=1)))
    assert await refusal(today) == ("invalid_input", "certificate_expired")
    assert await expiry(file(signer(ends=midnight))) == date(2098, 6, 16)


UNUSABLE = {
    "another password": (file(signer(), password="otra"), "certificate_password"),
    "not a certificate": (b"synthetic file", "certificate_format"),
    "cut short": (GOOD[:-40], "certificate_format"),
    "no private key": (file(signer(), key=None), "certificate_invalid"),
    "no certificate": (file(None), "certificate_invalid"),
    "over": (file(signer(ends=NOW - timedelta(minutes=1))), "certificate_expired"),
    "not valid yet": (file(signer(starts=NOW + DAY)), "certificate_invalid"),
    "in the year 0": (file(ends_in(b"0000")), "certificate_format"),
    "in the year 1": (file(ends_in(b"0001")), "certificate_expired"),
}


@pytest.mark.parametrize(("raw", "code"), UNUSABLE.values(), ids=UNUSABLE)
async def test_a_file_that_cannot_sign_says_why(raw, code):
    assert await refusal(raw) == ("invalid_input", code)


async def test_a_password_that_the_library_cannot_take_is_refused_in_silence(capfd):
    """The library prints such a password on its error stream."""
    with pytest.raises(InvoiceError, match="certificate_format"):
        await expiry(GOOD, "a\0b")
    assert not capfd.readouterr().err


async def test_a_hostile_file_is_stopped_while_the_server_goes_on(monkeypatch, children):
    monkeypatch.setattr(certificate_file, "CPU_SECONDS", 1)
    opening, turns = asyncio.create_task(expiry(HOSTILE)), 0
    while not opening.done():
        await asyncio.sleep(0.01)
        turns += 1
    with pytest.raises(InvoiceError, match="certificate_format"):
        await opening
    ((process, *_),) = children
    assert process.returncode == -SIGXCPU
    assert turns > 20


async def test_a_slow_server_stops_the_work_and_does_not_blame_the_file(
    monkeypatch, children
):
    monkeypatch.setattr(certificate_file, "WALL_SECONDS", 0.2)
    assert await refusal(HOSTILE) == ("stale_version", "invoice_certificate_pending")
    ((process, *_),) = children
    assert process.returncode == -SIGKILL


async def test_an_upload_that_is_given_up_leaves_no_process(children):
    opening = asyncio.create_task(expiry(HOSTILE))
    while not (children or opening.done()):
        await asyncio.sleep(0.01)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    ((process, *_),) = children
    assert process.returncode == -SIGKILL


async def test_a_process_that_the_system_kills_does_not_blame_the_file(
    monkeypatch, tmp_path, logs
):
    killed = tmp_path / "killed.py"
    killed.write_text(f"import os; os.kill(os.getpid(), {SIGKILL:d})")
    monkeypatch.setattr(certificate_file.reader, "__file__", str(killed))
    with pytest.raises(InvoiceError, match="invoice_certificate_pending"):
        await expiry(GOOD)
    assert "the file was not read (exit -9)" in " ".join(logs)


@pytest.mark.parametrize(
    ("people", "opened"),
    [("ABCDE", "AB"), ("AAAB", "AB")],
    ids=["two in all", "one each, so another person gets in"],
)
async def test_few_files_are_open_at_once_and_the_next_one_does_not_wait(
    children, people, opened
):
    ids = {person: uuid4() for person in people}
    ends = await asyncio.gather(*(refusal(b"no file", ids[person]) for person in people))
    was_read, busy = (
        ("invalid_input", "certificate_format"),
        ("stale_version", "invoice_certificate_pending"),
    )
    assert set(ends) == {was_read, busy}
    read = [who for who, end in zip(people, ends, strict=True) if end == was_read]
    assert ("".join(read), len(children)) == (opened, 2)
    assert await refusal(b"no file", ids["A"]) == was_read


async def test_only_the_pipe_carries_the_file_and_its_password(
    monkeypatch, children, logs
):
    """No command and no log has them, and the process gets no setting of ours."""
    await expiry(GOOD)
    with pytest.raises(InvoiceError):
        await expiry(GOOD, "otra")
    monkeypatch.setattr(certificate_file, "WALL_SECONDS", 0.2)
    with pytest.raises(InvoiceError):
        await expiry(HOSTILE)
    assert [settings["env"] for *_, settings in children] == [{"LC_ALL": "C"}] * 3
    said = " ".join([*logs, *(word for _, command, _ in children for word in command)])
    assert "the file was not read (timeout)" in said
    assert PASSWORD not in said and "Hotel Brisa" not in said
