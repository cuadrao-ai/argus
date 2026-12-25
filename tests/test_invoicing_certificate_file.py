"""An uploaded certificate file says itself when it ends. A process of its own opens
it, under a limit, and nothing else of the file leaves that process."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from signal import SIGKILL, SIGXCPU

import pytest
from argus.domain.business.invoicing import certificate_file
from argus.domain.business.invoicing.certificate import forward_certificate
from argus.domain.business.invoicing.store import InvoiceError
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import PrivateFormat, pkcs12
from loguru import logger
from pydantic import SecretStr

from tests.ecf_signing_support import fake_certificate, fake_key
from tests.invoice_issuance_support import KEY, Untouched

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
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


def file(
    *,
    key=KEY,
    certified: bool = True,
    password: str = PASSWORD,
    encryption=PBES.PBESv2SHA256AndAES256CBC,
    check=hashes.SHA256,
    starts: datetime = NOW - DAY,
    ends: datetime = LAST,
    issuers=None,
) -> bytes:
    signer = fake_certificate(KEY, not_before=starts, not_after=ends)
    locked = (
        PrivateFormat.PKCS12.encryption_builder()
        .kdf_rounds(2048)
        .key_cert_algorithm(encryption)
        .hmac_hash(check())
        .build(password.encode())
    )
    return pkcs12.serialize_key_and_certificates(
        None, key, signer if certified else None, issuers, locked
    )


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


#: About a minute of work, and more on a small server.
HOSTILE = asks_for(2**31 - 1)


async def expiry(raw: bytes) -> date:
    return await certificate_file.certificate_expiry(raw, SecretStr(PASSWORD))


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
    "AES-256": (file(), {AES_256}),
    "3DES with SHA-1": (
        file(encryption=PBES.PBESv1SHA1And3KeyTripleDESCBC, check=hashes.SHA1),
        {TRIPLE_DES},
    ),
    "RC2-40 and 3DES with SHA-1": (OLD_FILE, {RC2_40, TRIPLE_DES}),
}


@pytest.mark.parametrize(("raw", "encryption"), KINDS.values(), ids=KINDS)
async def test_modern_and_old_files_say_when_they_end(raw, encryption):
    assert {kind for kind in (AES_256, TRIPLE_DES, RC2_40) if kind in raw} == encryption
    assert await expiry(raw) == LAST.date()
    with pytest.raises(InvoiceError, match="certificate_password"):
        await certificate_file.certificate_expiry(raw, SecretStr("otra"))


async def test_the_day_is_the_one_in_santo_domingo_and_of_the_certificate_that_signs():
    issuer = fake_certificate(OTHER_KEY, not_after=LAST)
    ends = datetime(2098, 1, 1, 3, 59, tzinfo=timezone.utc)
    assert await expiry(file(ends=ends, issuers=[issuer])) == date(2097, 12, 31)


UNUSABLE = {
    "another password": (file(password="otra"), "certificate_password"),
    "not a certificate": (b"synthetic file", "certificate_format"),
    "cut short": (file()[:-40], "certificate_format"),
    "no private key": (file(key=None), "certificate_invalid"),
    "no certificate": (file(certified=False), "certificate_invalid"),
    "over": (file(ends=NOW - HOUR), "certificate_expired"),
    "not valid yet": (file(starts=NOW + HOUR), "certificate_invalid"),
}


@pytest.mark.parametrize(("raw", "code"), UNUSABLE.values(), ids=UNUSABLE)
async def test_a_file_that_cannot_sign_reaches_neither_the_database_nor_the_service(
    raw, code
):
    nobody = Untouched()
    with pytest.raises(InvoiceError) as refusal:
        await forward_certificate(nobody, nobody, None, nobody, raw, SecretStr(PASSWORD))
    assert (refusal.value.result.outcome, refusal.value.code) == ("invalid_input", code)


async def test_a_password_that_the_library_cannot_take_is_refused():
    with pytest.raises(InvoiceError, match="certificate_format"):
        await certificate_file.certificate_expiry(file(), SecretStr("a\0b"))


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
    with pytest.raises(InvoiceError) as refusal:
        await expiry(HOSTILE)
    assert refusal.value.result.outcome == "stale_version"
    assert refusal.value.code == "invoice_certificate_pending"
    ((process, *_),) = children
    assert process.returncode == -SIGKILL


async def test_only_two_files_are_open_at_once(children):
    raw = file()
    results = await asyncio.gather(
        *(expiry(raw) for _ in range(5)), return_exceptions=True
    )
    codes = [getattr(result, "code", result) for result in results]
    assert codes == [LAST.date()] * 2 + ["invoice_certificate_pending"] * 3
    assert len(children) == 2
    assert await expiry(raw) == LAST.date()


async def test_only_the_pipe_carries_the_file_and_its_password(
    monkeypatch, children, logs
):
    """No command and no log has them, and the process gets no setting of ours."""
    await expiry(file())
    with pytest.raises(InvoiceError):
        await expiry(file(password="otra"))
    monkeypatch.setattr(certificate_file, "WALL_SECONDS", 0.2)
    with pytest.raises(InvoiceError):
        await expiry(HOSTILE)
    assert [settings["env"] for *_, settings in children] == [{"LC_ALL": "C"}] * 3
    said = " ".join([*logs, *(word for _, command, _ in children for word in command)])
    assert "the file was not read (timeout)" in said
    assert PASSWORD not in said and "Hotel Brisa" not in said
