"""The same page coordinates serve evidence and the viewer."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_DOCUMENT_PAGES = 8
ReceiptPage = Annotated[int, Field(ge=1, le=MAX_DOCUMENT_PAGES)]


class ReceiptArea(BaseModel):
    """A document's bounds in the original, oriented page's coordinates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def nonempty(self) -> "ReceiptArea":
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("document area must have width and height")
        return self


class ReceiptDocumentCrop(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    page: ReceiptPage = Field(strict=True)
    area: ReceiptArea
