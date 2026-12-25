"""When an uploaded certificate ends, read from the file itself.

The file says how much work it takes to open, so a process of its own opens it, under
a limit that stops it. The file and its password go nowhere else from here."""

from __future__ import annotations

import asyncio
import sys
from datetime import date, datetime
from signal import SIGXCPU
from uuid import UUID

from loguru import logger
from pydantic import SecretStr

from argus.domain.business.ledger import business_day
from argus.domain.ingestion.documents.rebuilt import capped_command

from . import _certificate_reader as reader
from .setup import certificate_over
from .store import InvoiceError

#: The cost of the file itself. A good one takes a small part of it.
CPU_SECONDS = 2
#: The load of this server, which says nothing about the file.
WALL_SECONDS = 10
_VERDICTS = {
    reader.WRONG_PASSWORD: "certificate_password",
    reader.UNREADABLE: "certificate_format",
    reader.CANNOT_SIGN: "certificate_invalid",
    -SIGXCPU: "certificate_format",
}
#: The files that this server opens at once.
AT_ONCE = 2
#: Who has a file open here now. One each, so no one person keeps the others out.
_opening: set[UUID] = set()


def _try_again(reason: str) -> InvoiceError:
    logger.warning("Invoice certificate: the file was not read ({})", reason)
    return InvoiceError("stale_version", "invoice_certificate_pending")


async def certificate_expiry(file: bytes, password: SecretStr, person: UUID) -> date:
    """The last day of a certificate that can sign now. Nobody waits for a place."""
    if person in _opening or len(_opening) >= AT_ONCE:
        raise _try_again("busy")
    _opening.add(person)
    try:
        code, ends = await _open(file, password.get_secret_value().encode())
    finally:
        _opening.remove(person)
    if code in _VERDICTS:
        raise InvoiceError("invalid_input", _VERDICTS[code])
    if code:
        raise _try_again(f"exit {code}")
    try:
        last_day = business_day(datetime.fromisoformat(ends))
    except OverflowError:  # The first hours of the calendar.
        last_day = date.min
    if certificate_over(last_day):
        raise InvoiceError("invalid_input", "certificate_expired")
    return last_day


async def _open(file: bytes, password: bytes) -> tuple[int, str]:
    """How the process ended, and what it printed."""
    try:
        process = await asyncio.create_subprocess_exec(
            *capped_command([sys.executable, "-I", reader.__file__], CPU_SECONDS),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            # The library can print the password here.
            stderr=asyncio.subprocess.DEVNULL,
            env={"LC_ALL": "C"},
        )
    except OSError as error:
        raise _try_again(f"no process: {error.strerror}") from None
    try:
        printed, _ = await asyncio.wait_for(
            process.communicate(len(password).to_bytes(2, "big") + password + file),
            WALL_SECONDS,
        )
    except asyncio.TimeoutError:
        raise _try_again("timeout") from None
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
    return process.returncode, printed.decode().strip()
