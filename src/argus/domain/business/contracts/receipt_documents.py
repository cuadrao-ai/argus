"""Creating drafts for selected documents is a human command."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator

from argus.domain.business.contracts.facts import Contract


class CreateReceiptDocuments(Contract):
    version: int = Field(ge=1, strict=True)
    document_indexes: tuple[Annotated[int, Field(ge=1, strict=True)], ...] = Field(
        min_length=1, max_length=300, json_schema_extra={"uniqueItems": True}
    )

    @field_validator("document_indexes")
    @classmethod
    def distinct(cls, indexes: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(indexes)) != len(indexes):
            raise ValueError("document indexes must be distinct")
        return indexes


class CreateReceiptDocumentsCommand(CreateReceiptDocuments):
    action: Literal["create_receipt_documents"] = "create_receipt_documents"
    draft_id: UUID


class CreatedReceiptDocuments(Contract):
    draft_ids: tuple[UUID, ...]
