"""Send once, then settle anything uncertain by reading, never by sending again."""

from __future__ import annotations

import asyncio
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import segno
from loguru import logger
from lxml import etree

from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceIssue,
    PrintVerification,
)
from argus.domain.business.contracts.invoicing import Invoice
from argus.domain.ingestion.documents.ecf_checks import read_ecf

from .artifacts import ArtifactError, verify_pdf, verify_xml
from .issuance_policy import ACCEPTED, CLOSED, TEMPORARY_REFUSAL
from .issue_store import ANSWER_TIME, IssueRow, IssueStore
from .provider_client import (
    FiscalProvider,
    FiscalProviderError,
    ProviderDocument,
    emission_hint,
)
from .store import Store

_LEGAL_ACCEPTED = frozenset({"ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS"})
#: An original that is not the one that was sent, or that cannot be read.
_BAD_ORIGINAL = (ValueError, ArithmeticError, etree.XMLSyntaxError)


@dataclass(frozen=True)
class ArtifactIdentity:
    issuer: str
    number: str
    payload: dict[str, Any]


def _identity(row: IssueRow) -> ArtifactIdentity:
    return ArtifactIdentity(row["issuer"], row["number"], row["payload"])


def _verification(doc: ProviderDocument) -> PrintVerification | None:
    if not (doc.security_code and doc.qr_url and doc.signed_at):
        return None
    return PrintVerification(
        qr_url=doc.qr_url,
        qr_data_url=segno.make_qr(doc.qr_url).png_data_uri(scale=6),
        security_code=doc.security_code,
        signed_on=doc.signed_at.isoformat(),
    )


def _args(row: IssueRow) -> tuple[str, str, str, str]:
    return row["company_id"], row["issuer"], row["kind"], row["number"]


def _trace(step: str, row: IssueRow, error: Exception) -> None:
    """Shows us an answer that could not be used. Our own codes hold no private
    data. The text of any other error can."""
    known = isinstance(error, (FiscalProviderError, ArtifactError))
    code = str(error) if known else type(error).__name__
    logger.warning("business_invoice_{}_failed code={} attempt={}", step, code, row["id"])


def _accepted_one(
    row: IssueRow, matches: tuple[ProviderDocument, ...]
) -> ProviderDocument | None:
    """The one accepted document of the number. Two are left to a person."""
    accepted = [doc for doc in matches if doc.legal in _LEGAL_ACCEPTED]
    if len(accepted) > 1:
        _trace("lookup", row, FiscalProviderError("number_accepted_twice"))
    return accepted[0] if len(accepted) == 1 else None


class IssueService:
    def __init__(
        self, store: IssueStore, provider: FiscalProvider, callback_secret: str
    ) -> None:
        self.store, self.provider, self._secret = store, provider, callback_secret

    async def _invoice(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
    ) -> Invoice:
        return await asyncio.to_thread(
            Store(self.store.pool).invoice, actor, grant, invoice_id
        )

    async def issue(
        self,
        actor: TrustedActor,
        grant: UUID | None,
        invoice_id: UUID,
        body: InvoiceIssue,
    ) -> Invoice:
        claim = await asyncio.to_thread(self.store.claim, actor, grant, invoice_id, body)
        if claim is not None:
            await self._send(claim)
        return await self._invoice(actor, grant, invoice_id)

    async def _send(self, claim: IssueRow) -> None:
        first = claim["first_contact"]
        try:
            try:
                doc = await self.provider.create(*_args(claim), claim["payload"])
            except FiscalProviderError as refusal:
                if refusal.code != TEMPORARY_REFUSAL or not refusal.no_document:
                    raise
                first = False
                doc = await self.provider.create(*_args(claim), claim["payload"])
            await self._observe(claim, doc)
        except asyncio.CancelledError:
            await asyncio.shield(
                asyncio.to_thread(self.store.unknown, claim, "send_interrupted")
            )
            raise
        except FiscalProviderError as error:
            _trace("send", claim, error)
            await asyncio.to_thread(self.store.failed, claim, error, first=first)

    async def reconcile(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
    ) -> Invoice:
        """Read what became of the last attempt. A failed read changes nothing."""
        row = await asyncio.to_thread(self.store.latest, actor, grant, invoice_id)
        if (
            row is not None
            and row["state"] not in CLOSED
            and not (row["state"] in ACCEPTED and row["artifacts_ready"])
        ):
            try:
                if row["provider_document_id"]:
                    await self._observe(
                        row,
                        await self.provider.get(*_args(row), row["provider_document_id"]),
                    )
                elif datetime.now(timezone.utc) - row["created_at"] > ANSWER_TIME:
                    found = _accepted_one(row, await self.provider.find(*_args(row)))
                    if found is None or not await self._attach(row, found):
                        await asyncio.to_thread(
                            self.store.unknown, row, "awaiting_confirmation"
                        )
            except FiscalProviderError as error:
                _trace("read", row, error)
        return await self._invoice(actor, grant, invoice_id)

    def authenticate(self, supplied: str) -> None:
        if (
            not self._secret
            or len(supplied) > 1024
            or not hmac.compare_digest(self._secret.encode(), supplied.encode())
        ):
            raise PermissionError("invoice_callback_authentication")

    async def callback(self, raw: bytes) -> bool:
        """A callback only says which document to read. False for a test message.
        One attempt that cannot be read does not hide the attempts after it."""
        hint = emission_hint(raw)
        if hint is None:
            return False
        unread: FiscalProviderError | None = None
        for row in await asyncio.to_thread(self.store.named_by, hint):
            known = row["provider_document_id"] is not None
            if known and row["artifacts_ready"]:
                return True
            try:
                doc = await self.provider.get(*_args(row), hint.document_id)
                if known:
                    await self._observe(row, doc)
                    return True
                if await self._attach(row, doc):
                    return True
            except FiscalProviderError as error:
                if error.code != "not_found":
                    unread = error
                    _trace("read", row, error)
        if unread is not None:
            raise unread
        return True

    async def _attach(self, row: IssueRow, doc: ProviderDocument) -> bool:
        """Give an unanswered attempt its document. A shared number proves nothing:
        the signed original must carry this attempt's own reference."""
        if doc.legal not in _LEGAL_ACCEPTED or not doc.xml_url:
            return False
        xml = await self.provider.artifact(doc, "xml")
        try:
            await self._check_xml(row, doc, xml)
        except _BAD_ORIGINAL as error:
            _trace("match", row, error)
            return False
        await self._observe(row, doc, checked_xml=xml)
        return True

    async def _observe(
        self, row: IssueRow, doc: ProviderDocument, *, checked_xml: bytes | None = None
    ) -> None:
        if (doc.company_id, doc.issuer, doc.kind, doc.number) != _args(row):
            raise FiscalProviderError("identity_mismatch")
        decided = doc.legal != "unreported"
        failed = doc.processing == "FAILED" and not decided
        state = await asyncio.to_thread(
            self.store.observe,
            row,
            provider_id=doc.document_id,
            legal="unconfirmed" if failed else doc.legal,
            # Until it decides, the service reports the number as free, then as used.
            consumed=doc.sequence_consumed if decided else None,
            evidence={
                "document_id": doc.document_id,
                "legal": doc.legal,
                "processing": doc.processing,
                "sequence_consumed": doc.sequence_consumed,
                "reasons": doc.reason_codes,
            },
            diagnostic=doc.reason_codes[0] if doc.reason_codes else None,
            verification=_verification(doc),
        )
        if state in ACCEPTED:
            try:
                await self._archive(row, doc, checked_xml)
            except (
                FiscalProviderError,
                OSError,
                asyncio.TimeoutError,
                *_BAD_ORIGINAL,
            ) as error:
                # The invoice is accepted. A later read can still save its originals.
                _trace("originals", row, error)

    async def _check_xml(self, row: IssueRow, doc: ProviderDocument, xml: bytes) -> None:
        identity = _identity(row)
        parsed = await asyncio.to_thread(read_ecf, xml)
        if (
            parsed is None
            or parsed.encf != identity.number
            or parsed.rnc_emisor != identity.issuer
            or parsed.signature.state != "verified"
        ):
            raise ArtifactError("invoice_xml_signature")
        if not doc.security_code or parsed.signature.security_code != doc.security_code:
            raise ArtifactError("invoice_xml_security_code")
        verify_xml(
            etree.fromstring(
                xml, etree.XMLParser(resolve_entities=False, no_network=True)
            ),
            identity,
        )

    async def _archive(
        self, row: IssueRow, doc: ProviderDocument, checked_xml: bytes | None
    ) -> None:
        xml = checked_xml
        if xml is None:
            xml = await self.provider.artifact(doc, "xml")
            await self._check_xml(row, doc, xml)
        pdf = await self.provider.artifact(doc, "pdf")
        await verify_pdf(pdf, _identity(row))
        await asyncio.to_thread(self.store.archive, row, doc.document_id, pdf, xml)
