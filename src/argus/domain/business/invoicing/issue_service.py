"""Contact once. Recover only by a scoped read, never by sending again."""

from __future__ import annotations

import asyncio
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import segno
from lxml import etree

from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceIssue,
    PrintVerification,
)
from argus.domain.business.contracts.invoicing import Invoice
from argus.domain.ingestion.documents.ecf_checks import read_ecf

from .artifacts import verify_pdf, verify_xml
from .issuance_policy import ACCEPTED, TERMINAL
from .issue_store import IssueRow, IssueStore
from .provider_client import (
    FiscalProvider,
    FiscalProviderError,
    ProviderDocument,
    emission_hint,
)
from .store import InvoiceError, Store

_LEGAL_ACCEPTED = {"ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS"}


@dataclass(frozen=True)
class ArtifactIdentity:
    issuer: str
    number: str
    payload: dict[str, Any]


def _verification(doc: ProviderDocument) -> PrintVerification | None:
    if not (doc.security_code and doc.qr_url and doc.signed_at):
        return None
    return PrintVerification(
        qr_url=doc.qr_url,
        qr_data_url=segno.make_qr(doc.qr_url).png_data_uri(scale=6),
        security_code=doc.security_code,
        signed_on=doc.signed_at.isoformat(),
    )


def _args(row: IssueRow) -> tuple:
    return row["company_id"], row["issuer"], row["kind"], row["number"]


def _candidate(matches: tuple[ProviderDocument, ...]) -> ProviderDocument | None:
    # A known refusal is evidence, not an accepted invoice. More than one
    # legal acceptance is ambiguous; never choose by arrival or provider id.
    accepted = [doc for doc in matches if doc.legal in _LEGAL_ACCEPTED]
    if len(accepted) == 1:
        return accepted[0]
    return matches[0] if not accepted and len(matches) == 1 else None


class IssueService:
    def __init__(
        self, store: IssueStore, provider: FiscalProvider, callback_secret: str
    ) -> None:
        self.store, self.provider, self._secret = store, provider, callback_secret

    async def issue(
        self,
        actor: TrustedActor,
        grant: UUID | None,
        invoice_id: UUID,
        body: InvoiceIssue,
    ) -> Invoice:
        claim = await asyncio.to_thread(self.store.claim, actor, grant, invoice_id, body)
        if claim is not None:
            try:
                observation = await self.provider.create(*_args(claim), claim["payload"])
                await self._observe(claim, observation)
            except asyncio.CancelledError:
                await asyncio.shield(
                    asyncio.to_thread(self.store.unknown, claim["id"], "send_interrupted")
                )
                raise
            except FiscalProviderError as error:
                await asyncio.to_thread(self.store.unknown, claim["id"], error.code)
        return await asyncio.to_thread(
            Store(self.store.pool).invoice, actor, grant, invoice_id
        )

    async def reconcile(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
    ) -> Invoice:
        row = await asyncio.to_thread(
            self.store.read_for_reconciliation, actor, grant, invoice_id
        )
        if row and (
            row["state"] not in TERMINAL
            or (row["state"] in ACCEPTED and not row["artifacts_ready"])
        ):
            provider_id = row["provider_document_id"]
            if provider_id or datetime.now(timezone.utc) - row["created_at"] > timedelta(
                seconds=30
            ):
                try:
                    observation = (
                        await self.provider.get(*_args(row), provider_id)
                        if provider_id
                        else _candidate(await self.provider.find(*_args(row)))
                    )
                    if observation is not None:
                        if provider_id:
                            await self._observe(row, observation)
                        else:
                            await self._correlate(row, observation)
                    else:
                        await asyncio.to_thread(
                            self.store.unknown, row["id"], "awaiting_confirmation"
                        )
                except FiscalProviderError:
                    # The stored legal outcome remains the truth when a read fails.
                    pass
        return await asyncio.to_thread(
            Store(self.store.pool).invoice, actor, grant, invoice_id
        )

    def authenticate(self, supplied: str) -> None:
        if (
            not self._secret
            or len(supplied) > 1024
            or not hmac.compare_digest(self._secret.encode(), supplied.encode())
        ):
            raise PermissionError("invoice_callback_authentication")

    async def callback(self, raw: bytes) -> bool:
        hint = emission_hint(raw)
        if hint is None:
            return False
        row = await asyncio.to_thread(self.store.by_number, hint.issuer, hint.number)
        if row is not None:
            known = row["provider_document_id"]
            if known is not None and (
                known != hint.document_id or row["artifacts_ready"]
            ):
                return True
            observation = await self.provider.get(*_args(row), hint.document_id)
            if known:
                await self._observe(row, observation)
            else:
                await self._correlate(row, observation)
        return True

    async def _correlate(self, row: IssueRow, doc: ProviderDocument) -> None:
        """Unknown IDs cannot pin an invoice merely by sharing its e-NCF."""

        if doc.legal not in _LEGAL_ACCEPTED or not doc.xml_url:
            await asyncio.to_thread(
                self.store.unknown, row["id"], "awaiting_confirmation"
            )
            return
        xml = await self.provider.artifact(doc, "xml")
        try:
            await self._check_xml(row, doc, xml)
        except (ValueError, etree.XMLSyntaxError):
            await asyncio.to_thread(
                self.store.unknown, row["id"], "invoice_observation_conflict"
            )
            return
        await self._observe(row, doc, checked_xml=xml)

    async def _observe(
        self, row: IssueRow, doc: ProviderDocument, *, checked_xml: bytes | None = None
    ) -> None:
        if (doc.company_id, doc.issuer, doc.kind, doc.number) != _args(row):
            raise FiscalProviderError("identity_mismatch")
        evidence = {
            "document_id": doc.document_id,
            "legal": doc.legal,
            "processing": doc.processing,
            "sequence_consumed": doc.sequence_consumed,
            "reasons": doc.reason_codes,
        }
        state = await asyncio.to_thread(
            self.store.observe,
            row,
            provider_id=doc.document_id,
            legal="unconfirmed"
            if doc.processing == "FAILED" and doc.legal == "unreported"
            else doc.legal,
            evidence=evidence,
            diagnostic=doc.reason_codes[0] if doc.reason_codes else None,
            verification=_verification(doc),
        )
        if (
            state in ACCEPTED
            and doc.legal in _LEGAL_ACCEPTED
            and doc.pdf_url
            and doc.xml_url
        ):
            try:
                await self._archive(row, doc, checked_xml=checked_xml)
            except (
                FiscalProviderError,
                ValueError,
                OSError,
                etree.XMLSyntaxError,
                asyncio.TimeoutError,
            ):
                # There is legal evidence, but no private printable copy yet.
                # An exact status read can recover the originals later.
                return

    async def _check_xml(self, row: IssueRow, doc: ProviderDocument, xml: bytes) -> None:
        identity = ArtifactIdentity(row["issuer"], row["number"], row["payload"])
        parsed = await asyncio.to_thread(read_ecf, xml)
        if (
            parsed is None
            or parsed.encf != identity.number
            or parsed.rnc_emisor != identity.issuer
            or parsed.signature.state != "verified"
        ):
            raise ValueError("invoice_xml_signature")
        if not doc.security_code or parsed.signature.security_code != doc.security_code:
            raise ValueError("invoice_xml_security_code")
        tree = etree.fromstring(
            xml, etree.XMLParser(resolve_entities=False, no_network=True)
        )
        verify_xml(tree, identity)

    async def _archive(
        self, row: IssueRow, doc: ProviderDocument, *, checked_xml: bytes | None
    ) -> None:
        identity = ArtifactIdentity(row["issuer"], row["number"], row["payload"])
        xml = checked_xml
        if xml is None:
            xml = await self.provider.artifact(doc, "xml")
            await self._check_xml(row, doc, xml)
        pdf = await self.provider.artifact(doc, "pdf")
        await verify_pdf(pdf, identity)
        await asyncio.to_thread(self.store.archive, row, doc.document_id, pdf, xml)


def archive_bytes(
    store: IssueStore, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
) -> tuple[bytes, bytes]:
    from hashlib import sha256

    from argus.domain.business.authority import authorize

    with store.pool.connection() as db, db.transaction():
        authorize(db, actor, grant).require("download")
        row = db.execute(
            "select a.pdf,a.xml,a.pdf_sha256,a.xml_sha256 from public.business_invoice_archive a"
            " join public.business_invoice_issues i on i.id=a.issue_id and i.space_id=a.space_id"
            " where i.space_id=%s and i.invoice_id=%s and i.state in ('accepted','accepted_conditional')",
            (actor.space_id, invoice_id),
        ).fetchone()
    if row is None:
        raise ActionError("not_found", "business_record_not_found")
    pdf, xml = bytes(row[0]), bytes(row[1])
    if sha256(pdf).hexdigest() != row[2] or sha256(xml).hexdigest() != row[3]:
        raise InvoiceError("stale_version", "invoice_artifact_unavailable")
    return pdf, xml
