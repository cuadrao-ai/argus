"""The few facts read from the fiscal service. A callback never proves a status."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from argus.domain.business.contracts.invoice_issuance import AuthorityReason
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
    "AEP2018": "certificate_invalid",
}
#: Codes that speak of a document which the service already has or sent.
_DOCUMENT_EXISTS = frozenset({"AP3005", "AP3009", "AP3010"})
#: Refusals that do not say whether the request was handled.
_UNSETTLED_STATUS = frozenset({408, 409, 425})
_SENTENCE_LIMIT = 200


@dataclass(frozen=True)
class EmissionHint:
    """What a callback names. The issuer is absent when the body omits it."""

    issuer: str | None
    number: str
    document_id: str
    kind: Kind


@dataclass(frozen=True)
class ProviderDocument:
    issuer: str
    number: str
    document_id: str
    kind: Kind
    company_id: str
    processing: str
    legal: str
    sequence_consumed: bool | None = None
    security_code: str | None = field(default=None, repr=False)
    signed_at: datetime | None = None
    qr_url: str | None = field(default=None, repr=False)
    reason_codes: tuple[str, ...] = ()
    authority_reason: AuthorityReason | None = field(default=None, repr=False)
    xml_url: str | None = field(default=None, repr=False)
    pdf_url: str | None = field(default=None, repr=False)


def valid_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value):
        raise FiscalProviderError("invalid_provider_id")
    return value


def valid_issuer(issuer: str) -> None:
    if not isinstance(issuer, str) or not re.fullmatch(r"[0-9]{9}(?:[0-9]{2})?", issuer):
        raise FiscalProviderError("identity_mismatch")


def valid_number(kind: str, number: Any) -> None:
    if (
        not isinstance(kind, str)
        or kind not in TYPES
        or not isinstance(number, str)
        or not re.fullmatch(kind + r"[0-9]{10}", number)
    ):
        raise FiscalProviderError("identity_mismatch")


def scope(issuer: str, kind: Kind, number: str) -> None:
    valid_issuer(issuer)
    valid_number(kind, number)


def document_number(row: dict) -> str | None:
    full, alias = row.get("documentNumber"), row.get("encf")
    if full is not None and alias is not None and full != alias:
        raise FiscalProviderError("identity_mismatch")
    return full if full is not None else alias


def names_another(row: dict, issuer: str) -> bool:
    """Some answers name no issuer. The request named the company, so only a
    different issuer contradicts it."""
    stated = row.get("companyIdentification")
    return stated is not None and str(stated) != issuer


def emission_hint(raw: bytes) -> EmissionHint | None:
    """What a callback names, or None for a test message. A body that names no
    document has its own code, which a failed read of the document never has."""
    try:
        return _named_document(raw)
    except FiscalProviderError:
        raise FiscalProviderError("invalid_callback") from None


def _named_document(raw: bytes) -> EmissionHint | None:
    if len(raw) > 32768:
        raise FiscalProviderError("invalid_callback")
    data = read_json(raw)
    if data == {"message": "Test message"}:
        return None
    if not isinstance(data, dict):
        raise FiscalProviderError("invalid_callback")
    number = document_number(data)
    kind = number[:3] if isinstance(number, str) else ""
    issuer = data.get("companyIdentification")
    if issuer is not None:
        issuer = str(issuer)
        valid_issuer(issuer)
    valid_number(kind, number)
    if data.get("type", TYPES[kind][1]) != TYPES[kind][1]:
        raise FiscalProviderError("identity_mismatch")
    return EmissionHint(issuer, number, valid_id(data.get("id")), kind)


def _error_codes(raw: bytes) -> list[str]:
    """The codes an error body states. Its messages are never read."""
    try:
        data = read_json(raw)
    except FiscalProviderError:
        return []
    if not isinstance(data, dict):
        return []
    errors = data.get("errors")
    entries = [
        data,
        data.get("error"),
        *(errors[:16] if isinstance(errors, list) else []),
    ]
    codes = (entry.get("code") for entry in entries if isinstance(entry, dict))
    return [code for code in codes if isinstance(code, str)]


def provider_error(status: int, raw: bytes) -> FiscalProviderError:
    """A refusal leaves no document. A code that speaks of one, or an authority
    code that is not known here, says that there may be one."""
    codes = _error_codes(raw)
    refused = (
        400 <= status < 500
        and status not in _UNSETTLED_STATUS
        and not any(
            c in _DOCUMENT_EXISTS or (c.startswith("AEP") and c not in ERROR_CODES)
            for c in codes
        )
    )
    known = next((ERROR_CODES[c] for c in codes if c in ERROR_CODES), None)
    refusal = "not_found" if status == 404 else "provider_refused"
    return FiscalProviderError(
        known or (refusal if refused else "transport_uncertain"), no_document=refused
    )


def safe_code(value: Any) -> str | None:
    if isinstance(value, (int, str)) and re.fullmatch(
        r"(?:[0-9]{1,6}|A(?:E)?P[0-9]{4})", str(value)
    ):
        return str(value)
    return None


def _sentence(value: Any) -> str:
    """Text of the authority as one bounded line that can be stored and shown."""
    words = value.split() if isinstance(value, str) else []
    line = "".join(char for char in " ".join(words) if char.isprintable())
    return line if len(line) <= _SENTENCE_LIMIT else line[: _SENTENCE_LIMIT - 1] + "…"


def _authority_reasons(entries: Any) -> list[AuthorityReason]:
    return [
        AuthorityReason(code=code, message=_sentence(entry.get("valor")))
        for entry in (entries[:16] if isinstance(entries, list) else [])
        if isinstance(entry, dict) and (code := safe_code(entry.get("codigo")))
    ]


def _failure(sentence: Any) -> str:
    """The code for a failed document that has at most a sentence and no code."""
    about = sentence.lower() if isinstance(sentence, str) else ""
    return "certificate_invalid" if "certificado" in about else "processing_failed"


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
        names_another(obj, issuer)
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
    reasons = _authority_reasons(government.get("value"))
    codes = [reason.code for reason in reasons]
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

    processing, legal = state("status", PROCESSING), state("legalStatus", LEGAL)
    if not any(codes) and (processing, legal) == ("FAILED", "unreported"):
        codes = [_failure(government.get("error"))]
    return ProviderDocument(
        issuer,
        number,
        ident,
        kind,
        company_id,
        processing,
        legal,
        obj["sequenceConsumed"]
        if isinstance(obj.get("sequenceConsumed"), bool)
        else None,
        security or None,
        signed or None,
        qr.url if qr else None,
        tuple(dict.fromkeys(c for c in codes if c)),
        reasons[0] if reasons else None,
        link("xml"),
        link("pdf"),
    )
