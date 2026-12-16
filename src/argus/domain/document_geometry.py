"""The same page coordinates serve evidence and the viewer."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_DOCUMENT_PAGES = 8
PurchasePage = Annotated[int, Field(ge=1, le=MAX_DOCUMENT_PAGES)]


class ReceiptArea(BaseModel):
    """A purchase's bounds in the original, oriented page's coordinates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def nonempty(self) -> "ReceiptArea":
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("purchase area must have width and height")
        return self


class PurchaseCrop(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    page: PurchasePage = Field(strict=True)
    area: ReceiptArea
