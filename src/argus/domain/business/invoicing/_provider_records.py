"""Parse the minimum information needed from fiscal responses. Webhooks never attest a status."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url

from ._provider_wire import FiscalProviderError, read_json

Kind = Literal["E31", "E32"]
TYPES = {"E31": ("fiscal-invoices", "fiscalInvoice"), "E32": ("invoices", "invoice")}
PROCESSING = {
    "REGISTERED",
    "TO_SEND",
    "WAITING_RESPONSE",
    "TO_NOTIFY",
    "FINISHED",
    "FAILED",
}
LEGAL = {"ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS", "REJECTED"}
ERROR_CODES = {
    "AP1001": "certificate_invalid",
    "AP1003": "certificate_required",
    "AP1005": "certificate_expired",
    "AP1007": "certificate_invalid",
    "AP1010": "certificate_password",
    "AP1011": "certificate_format",
    "AP1012": "certificate_format",
    "AP1013": "certificate_expired",
    "AP1016": "identity_mismatch",
    "AP3001": "number_already_used",
    "AP3011": "number_in_progress",
    "AEP2009": "temporary_authority_error",
}


@dataclass(frozen=True)
class CertificateResult:
    company_id: str
    expires_on: date


@dataclass(frozen=True)
class EmissionHint:
    issuer: str
    number: str
    document_id: str
    kind: Kind


@dataclass(frozen=True)
class ProviderDocument(EmissionHint):
    company_id: str
    processing: str
    legal: str
    sequence_consumed: bool | None = None
    security_code: str | None = field(default=None, repr=False)
    signed_at: datetime | None = None
    qr_url: str | None = field(default=None, repr=False)
    reason_codes: tuple[str, ...] = ()
    xml_url: str | None = field(default=None, repr=False)
    pdf_url: str | None = field(default=None, repr=False)


def valid_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value):
        raise FiscalProviderError("invalid_provider_id")
    return value


def valid_issuer(issuer: str) -> None:
    if not isinstance(issuer, str) or not re.fullmatch(r"[0-9]{9}(?:[0-9]{2})?", issuer):
        raise FiscalProviderError("identity_mismatch")


def scope(issuer: str, kind: Kind, number: str) -> None:
    valid_issuer(issuer)
    if (
        not isinstance(kind, str)
        or kind not in TYPES
        or not isinstance(number, str)
        or not re.fullmatch(kind + r"[0-9]{10}", number)
    ):
        raise FiscalProviderError("identity_mismatch")


def document_number(row: dict) -> str | None:
    full, alias = row.get("documentNumber"), row.get("encf")
    if full is not None and alias is not None and full != alias:
        raise FiscalProviderError("identity_mismatch")
    return full if full is not None else alias


def emission_hint(raw: bytes) -> EmissionHint | None:
    if len(raw) > 32768:
        raise FiscalProviderError("invalid_callback")
    data = read_json(raw)
    if data == {"message": "Test message"}:
        return None
    if not isinstance(data, dict):
        raise FiscalProviderError("invalid_callback")
    number = document_number(data)
    kind = number[:3] if isinstance(number, str) else ""
    issuer = str(data.get("companyIdentification", ""))
    scope(issuer, kind, number)
    if data.get("type", TYPES[kind][1]) != TYPES[kind][1]:
        raise FiscalProviderError("identity_mismatch")
    return EmissionHint(issuer, number, valid_id(data.get("id")), kind)


def provider_error(status: int, raw: bytes) -> FiscalProviderError:
    fallback = "provider_refused" if 400 <= status < 500 else "transport_uncertain"
    try:
        data = read_json(raw)
    except FiscalProviderError:
        return FiscalProviderError(fallback)
    if isinstance(data, dict):
        errors = data.get("errors", [])
        entries = [
            data,
            data.get("error"),
            *(errors[:16] if isinstance(errors, list) else []),
        ]
        for item in entries:
            code = item.get("code") if isinstance(item, dict) else None
            if isinstance(code, str) and code in ERROR_CODES:
                return FiscalProviderError(ERROR_CODES[code])
    return FiscalProviderError(fallback)


def safe_code(value: Any) -> str | None:
    if isinstance(value, (int, str)) and re.fullmatch(
        r"(?:[0-9]{1,6}|A(?:E)?P[0-9]{4})", str(value)
    ):
        return str(value)
    return None


def parse_document(
    obj: Any,
    company_id: str,
    issuer: str,
    kind: Kind,
    number: str,
    document_id: str | None = None,
) -> ProviderDocument:
    if not isinstance(obj, dict):
        raise FiscalProviderError("invalid_provider_response")
    ident = valid_id(obj.get("id"))
    if (
        str(obj.get("companyIdentification", "")) != issuer
        or document_number(obj) != number
        or (document_id is not None and ident != document_id)
        or obj.get("type", TYPES[kind][1]) != TYPES[kind][1]
        or obj.get("idCompany", company_id) != company_id
    ):
        raise FiscalProviderError("identity_mismatch")
    url = obj.get("documentStampUrl")
    qr = None
    security = obj.get("securityCode")
    if security and (
        not isinstance(security, str)
        or not re.fullmatch(r"[A-Za-z0-9+/=_-]{1,16}", security)
    ):
        raise FiscalProviderError("invalid_provider_response")
    if url:
        qr = parse_dgii_url(url) if isinstance(url, str) else None
        if (
            not qr
            or qr.encf != number
            or qr.rnc_emisor != issuer
            or (security and qr.codigo_seguridad and qr.codigo_seguridad != security)
        ):
            raise FiscalProviderError("invalid_stamp")
    signed = obj.get("signatureDate")
    if signed:
        try:
            try:
                signed = datetime.fromisoformat(signed.replace("Z", "+00:00"))
            except ValueError:
                signed = datetime.strptime(signed, "%d-%m-%Y %H:%M:%S")
            if signed.tzinfo is None:
                signed = signed.replace(tzinfo=ZoneInfo("America/Santo_Domingo"))
        except (AttributeError, TypeError, ValueError):
            raise FiscalProviderError("invalid_provider_response") from None
    response = obj.get("governmentResponse")
    government = response if isinstance(response, dict) else {}
    entries = government.get("value", [])
    codes = (
        [
            safe_code(entry.get("codigo"))
            for entry in entries[:16]
            if isinstance(entry, dict)
        ]
        if isinstance(entries, list)
        else []
    )
    codes.append(safe_code(government.get("code")))
    if isinstance(obj.get("error"), dict):
        codes.append(safe_code(obj["error"].get("code")))

    def link(name: str) -> str | None:
        value = obj.get(name)
        if value is not None and (not isinstance(value, str) or len(value) > 8192):
            raise FiscalProviderError("invalid_provider_response")
        return value or None

    def state(name: str, allowed: set[str]) -> str:
        value = obj.get(name)
        return value if isinstance(value, str) and value in allowed else "unreported"

    return ProviderDocument(
        issuer,
        number,
        ident,
        kind,
        company_id,
        state("status", PROCESSING),
        state("legalStatus", LEGAL),
        obj["sequenceConsumed"]
        if isinstance(obj.get("sequenceConsumed"), bool)
        else None,
        security or None,
        signed or None,
        qr.url if qr else None,
        tuple(dict.fromkeys(c for c in codes if c)),
        link("xml"),
        link("pdf"),
    )
