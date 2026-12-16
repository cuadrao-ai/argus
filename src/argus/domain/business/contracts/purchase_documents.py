"""Creating drafts for selected purchases is a human command."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator

from argus.domain.business.contracts.facts import Contract


class CreatePurchaseDocuments(Contract):
    version: int = Field(ge=1, strict=True)
    purchase_indexes: tuple[Annotated[int, Field(ge=1, strict=True)], ...] = Field(
        min_length=1, max_length=300, json_schema_extra={"uniqueItems": True}
    )

    @field_validator("purchase_indexes")
    @classmethod
    def distinct(cls, indexes: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(indexes)) != len(indexes):
            raise ValueError("purchase indexes must be distinct")
        return indexes


class CreatePurchaseDocumentsCommand(CreatePurchaseDocuments):
    action: Literal["create_purchase_documents"] = "create_purchase_documents"
    draft_id: UUID


class CreatedPurchaseDocuments(Contract):
    draft_ids: tuple[UUID, ...]
