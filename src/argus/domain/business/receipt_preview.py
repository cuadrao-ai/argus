"""The inline representation of a retained Business document."""

from typing import TYPE_CHECKING

from pydantic import BaseModel, computed_field, model_validator

from argus.domain.ingestion.documents.objects import IMAGE_MEDIA_TYPES

RECEIPT_PREVIEW_TYPES = {
    **dict.fromkeys(IMAGE_MEDIA_TYPES, "image/jpeg"),
    "application/pdf": "application/pdf",
}


class ReceiptPreview(BaseModel):
    if TYPE_CHECKING:
        media_type: str | None

    @computed_field
    @property
    def preview_media_type(self) -> str | None:
        return RECEIPT_PREVIEW_TYPES.get(self.media_type or "")

    @model_validator(mode="before")
    @classmethod
    def _derive_preview_on_read(cls, value: object) -> object:
        if isinstance(value, dict) and "preview_media_type" in value:
            return {
                key: item for key, item in value.items() if key != "preview_media_type"
            }
        return value
