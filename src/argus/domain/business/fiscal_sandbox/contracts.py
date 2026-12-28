from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from argus.domain.business.contracts.facts import Contract
from argus.domain.idempotency import canonical_digest


class FiscalPrepare(Contract):
    case_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")


class FiscalSubmit(Contract):
    payload_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Case(Contract):
    invoice_id: UUID | None = None
    invoice_revision_id: UUID | None = None
    manifest_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    case_id: str
    document_key: str
    business_id: UUID
    account_key: str
    company_id: str
    issuer: str = Field(pattern=r"^[0-9]{9,11}$")
    kind: Literal["E31", "E32"]
    number: str = Field(pattern=r"^E3[12][0-9]{10}$")
    fixture_revision: str
    fixture_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    payload_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    payload: dict[str, Any]

    @model_validator(mode="after")
    def pinned(self) -> Case:
        linkage = (self.invoice_id, self.invoice_revision_id, self.manifest_digest)
        if any(value is not None for value in linkage) and not all(
            value is not None for value in linkage
        ):
            raise ValueError("fiscal_invoice_linkage")
        if (
            not self.number.startswith(self.kind)
            or canonical_digest(self.payload) != self.payload_digest
        ):
            raise ValueError("fiscal_manifest_identity")
        # The manifest, installed by the operator, is the sole payload owner.
        if self.payload.get("idDoc", {}).get(
            "encf"
        ) != self.number or "paymentType" not in self.payload.get("idDoc", {}):
            raise ValueError("fiscal_manifest_payload")
        if self.payload.get("sender", {}).get("rnc") != self.issuer or any(
            k in self.payload for k in ("company", "idCompany")
        ):
            raise ValueError("fiscal_manifest_company")
        return self
