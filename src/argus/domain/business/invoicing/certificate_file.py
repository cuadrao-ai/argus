"""When an uploaded certificate ends, read from the file itself.

The file says how much work it takes to open, so a process of its own opens it, under
a limit that stops it. The file and its password go nowhere else from here."""

from __future__ import annotations

import asyncio
import sys
from datetime import date, datetime
from signal import SIGXCPU

from loguru import logger
from pydantic import SecretStr

from argus.domain.business.ledger import business_day
from argus.domain.ingestion.documents.rebuilt import capped_command

from . import _certificate_reader as reader
from .store import InvoiceError

#: The cost of the file itself. A good one takes a small part of it.
CPU_SECONDS = 2
#: The load of this server, which says nothing about the file.
WALL_SECONDS = 10
_VERDICTS = {
    reader.WRONG_PASSWORD: "certificate_password",
    reader.UNREADABLE: "certificate_format",
    reader.CANNOT_SIGN: "certificate_invalid",
    reader.EXPIRED: "certificate_expired",
    -SIGXCPU: "certificate_format",
}
#: The files open at once in this server. The next one does not wait.
_opening = asyncio.Semaphore(2)


def _try_again(reason: str) -> InvoiceError:
    logger.warning("Invoice certificate: the file was not read ({})", reason)
    return InvoiceError("stale_version", "invoice_certificate_pending")


async def certificate_expiry(file: bytes, password: SecretStr) -> date:
    """The last day of a certificate that can sign now."""
    if _opening.locked():
        raise _try_again("busy")
    secret = password.get_secret_value().encode()
    async with _opening:
        process = await asyncio.create_subprocess_exec(
            *capped_command([sys.executable, "-I", reader.__file__], CPU_SECONDS),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={"LC_ALL": "C"},
        )
        try:
            ends, _ = await asyncio.wait_for(
                process.communicate(len(secret).to_bytes(2, "big") + secret + file),
                WALL_SECONDS,
            )
        except asyncio.TimeoutError:
            raise _try_again("timeout") from None
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()
    if process.returncode in _VERDICTS:
        raise InvoiceError("invalid_input", _VERDICTS[process.returncode])
    if process.returncode:
        raise _try_again(f"exit {process.returncode}")
    return business_day(datetime.fromisoformat(ends.decode().strip()))
