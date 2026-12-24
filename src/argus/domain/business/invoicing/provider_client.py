"""The one client for the outside fiscal service. An uncertain send is settled
only by reading, never by sending again."""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlencode

from pydantic import SecretStr

from ._provider_artifacts import artifact_bytes
from ._provider_records import (
    TYPES,
    CertificateResult,
    EmissionHint,
    Kind,
    ProviderDocument,
    document_number,
    emission_hint,
    parse_document,
    provider_error,
    scope,
    valid_id,
    valid_issuer,
)
from ._provider_wire import (
    API_ORIGIN,
    FiscalProviderError,
    SandboxTransport,
    Transport,
    read_json,
)

__all__ = [
    "CertificateResult",
    "EmissionHint",
    "FiscalProvider",
    "FiscalProviderError",
    "ProviderDocument",
    "emission_hint",
]

_COMPANY_FIELDS = frozenset({"name", "tradeName", "address", "province", "municipality"})
_PAGE_SIZE = 25
_MAX_PAGES = 20
_COMPANY_PAGE_SIZE = 100


def _no_email(value: Any) -> None:
    """No email field reaches the service, so it has nobody to write to."""
    if isinstance(value, dict):
        for name, child in value.items():
            key = "".join(c for c in str(name).lower() if c.isalnum())
            if "email" in key or key == "mail":
                raise FiscalProviderError("payload_disallowed", no_document=True)
            _no_email(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _no_email(child)


class FiscalProvider:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    @classmethod
    def sandbox(
        cls, api_origin: str, token: SecretStr, artifact_host: str
    ) -> FiscalProvider:
        return cls(SandboxTransport(api_origin, token, artifact_host))

    async def _json(self, method: str, path: str, body: dict | None = None) -> Any:
        _no_email(body)
        status, mime, raw = await self._transport.request(
            method, API_ORIGIN + path, json_body=body
        )
        if not 200 <= status < 300:
            raise provider_error(status, raw)
        if mime != "application/json" and not mime.endswith("+json"):
            raise FiscalProviderError("invalid_provider_response")
        return read_json(raw)

    async def create(
        self, company_id: str, issuer: str, kind: Kind, number: str, payload: dict
    ) -> ProviderDocument:
        header, sender = payload.get("idDoc"), payload.get("sender")
        if (
            not isinstance(header, dict)
            or header.get("encf") != number
            or not isinstance(sender, dict)
            or str(sender.get("rnc")) != issuer
            or any(
                k in payload for k in ("company", "idCompany", "companyIdentification")
            )
        ):
            raise FiscalProviderError("identity_mismatch", no_document=True)
        valid_id(company_id)
        scope(issuer, kind, number)
        obj = await self._json(
            "POST", "/" + TYPES[kind][0], {**payload, "company": {"id": company_id}}
        )
        return parse_document(obj, company_id, issuer, kind, number)

    async def get(
        self, company_id: str, issuer: str, kind: Kind, number: str, document_id: str
    ) -> ProviderDocument:
        valid_id(company_id)
        valid_id(document_id)
        scope(issuer, kind, number)
        obj = await self._json(
            "GET", f"/{TYPES[kind][0]}/{document_id}/idCompany/{company_id}"
        )
        return parse_document(obj, company_id, issuer, kind, number, document_id)

    async def find(
        self, company_id: str, issuer: str, kind: Kind, number: str
    ) -> tuple[ProviderDocument, ...]:
        """Every document of the number. The list only names candidates, and each
        one must pass a read inside the company."""
        valid_id(company_id)
        scope(issuer, kind, number)
        confirmed = {}
        seen_pages = set()
        for page in range(1, _MAX_PAGES + 1):
            query = urlencode(
                {"documentNumber": number, "limit": _PAGE_SIZE, "page": page}
            )
            obj = await self._json("GET", "/" + TYPES[kind][0] + "?" + query)
            rows = (
                obj
                if isinstance(obj, list)
                else obj.get("data")
                if isinstance(obj, dict)
                else None
            )
            if not isinstance(rows, list) or len(rows) > _PAGE_SIZE:
                raise FiscalProviderError("invalid_provider_response")
            ids = []
            for row in rows:
                if not isinstance(row, dict):
                    raise FiscalProviderError("invalid_provider_response")
                ident = valid_id(row.get("id"))
                ids.append(ident)
                if document_number(row) != number or (
                    row.get("companyIdentification") is not None
                    and str(row["companyIdentification"]) != issuer
                ):
                    continue
                if ident in confirmed:
                    continue
                try:
                    confirmed[ident] = await self.get(
                        company_id, issuer, kind, number, ident
                    )
                except FiscalProviderError as error:
                    # The list can name a document of another company.
                    if error.code != "not_found":
                        raise
            if len(rows) < _PAGE_SIZE:
                return tuple(confirmed.values())
            fingerprint = tuple(ids)
            if fingerprint in seen_pages:
                break
            seen_pages.add(fingerprint)
        raise FiscalProviderError("lookup_incomplete")

    async def associated_companies(self, issuer: str) -> tuple[str, ...]:
        """Every company with this tax ID, after a complete read. The account's
        own company is never one that a Business can take."""
        valid_issuer(issuer)
        query: dict[str, Any] = {"limit": _COMPANY_PAGE_SIZE}
        found: list[str] = []
        cursors: set[str] = set()
        while True:
            obj = await self._json("GET", "/companies/associated?" + urlencode(query))
            rows, cursor = _company_page(obj)
            found += (
                valid_id(row.get("id"))
                for row in rows
                if row["identification"] == issuer and row.get("type") != "main"
            )
            if cursor is None:
                return tuple(found)
            if cursor in cursors:
                raise FiscalProviderError("lookup_incomplete")
            cursors.add(cursor)
            query["from"] = cursor

    async def _read_company(self, company_id: str, issuer: str) -> dict:
        valid_id(company_id)
        valid_issuer(issuer)
        return _company(
            await self._json("GET", "/company/" + company_id), issuer, company_id
        )

    async def company(self, company_id: str, issuer: str) -> CertificateResult:
        """The verified company and the expiry of its certificate."""
        return _certificate_result(await self._read_company(company_id, issuer))

    async def certificate(
        self,
        company_id: str | None,
        issuer: str,
        company: dict,
        p12: bytes,
        password: SecretStr,
    ) -> CertificateResult:
        valid_issuer(issuer)
        if set(company) - _COMPANY_FIELDS or not p12 or not password.get_secret_value():
            raise FiscalProviderError("payload_disallowed", no_document=True)
        if company_id is not None:
            await self._read_company(company_id, issuer)
        body = {
            "certificate": {
                "name": "certificate",
                "extension": "p12",
                "content": base64.b64encode(p12).decode("ascii"),
                "password": password.get_secret_value(),
            },
        }
        if company_id is None:
            obj = await self._json(
                "POST",
                "/company",
                {**company, "type": "associated", "identification": issuer, **body},
            )
        else:
            obj = await self._json("PATCH", "/company/" + company_id, body)
        company_row = _company(obj, issuer, company_id)
        end = _certificate_end(company_row)
        if not end:
            return await self.company(valid_id(company_row.get("id")), issuer)
        return _certificate_result(company_row)

    async def artifact(
        self, document: ProviderDocument, kind: Literal["xml", "pdf"]
    ) -> bytes:
        return await artifact_bytes(self._transport, document, kind)


def _company(obj: Any, issuer: str, company_id: str | None) -> dict:
    if not isinstance(obj, dict):
        raise FiscalProviderError("identity_mismatch")
    if "company" in obj and ({"id", "identification"} & obj.keys()):
        raise FiscalProviderError("identity_mismatch")
    value = obj.get("company", obj)
    if (
        not isinstance(value, dict)
        or str(value.get("identification")) != issuer
        or (company_id is not None and value.get("id") != company_id)
    ):
        raise FiscalProviderError("identity_mismatch")
    notifications = value.get("notificationByEmail")
    if notifications is not None and (
        not isinstance(notifications, dict) or notifications.get("enabled") is not False
    ):
        raise FiscalProviderError("provider_delivery_enabled")
    return value


def _company_page(obj: Any) -> tuple[list[dict], str | None]:
    """One page and the cursor of the next. A page that does not say whether it
    is the last one is not an answer."""
    metadata = obj.get("metadata") if isinstance(obj, dict) else None
    rows = obj.get("associatedCompanies") if isinstance(obj, dict) else None
    if (
        not isinstance(metadata, dict)
        or "to" not in metadata
        or not isinstance(rows, list)
        or not all(
            isinstance(row, dict) and isinstance(row.get("identification"), str)
            for row in rows
        )
    ):
        raise FiscalProviderError("invalid_provider_response")
    if metadata.get("results_count", len(rows)) != len(rows):
        raise FiscalProviderError("lookup_incomplete")
    return rows, None if metadata["to"] is None else valid_id(metadata["to"])


def _certificate_end(company: dict) -> Any:
    certificate = company.get("certificate")
    return certificate.get("endDate") if isinstance(certificate, dict) else None


def _certificate_result(company: dict) -> CertificateResult:
    end = _certificate_end(company)
    try:
        expiry = datetime.fromisoformat(end.replace("Z", "+00:00")).date()
    except (TypeError, ValueError, AttributeError):
        raise FiscalProviderError("certificate_expiry_unavailable") from None
    return CertificateResult(valid_id(company.get("id")), expiry)
