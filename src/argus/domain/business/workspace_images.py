"""Business identity images, separate from invoice branding."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from typing import Annotated, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from argus.domain.profile_images.images import (
    OUTPUT_MEDIA_TYPE,
    Crop,
    InvalidImage,
    converted,
    crop_square,
    decode_upload,
    encode_webp,
)
from argus.domain.profile_images.objects import ProfileImageObjects

SOURCE_EDGE = 1280
RENDER_EDGE = 512
MAX_STORED_BYTES = 1024 * 1024


class DefaultAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["default"] = "default"


class AvatarAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["avatar"] = "avatar"
    token: Literal["ocean", "ember", "gold", "slate", "teal", "indigo", "plum"]
    mark: Literal["initials", "icon"]


class ImageAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["image"] = "image"
    asset_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    crop: Crop


Appearance = Annotated[
    DefaultAppearance | AvatarAppearance | ImageAppearance, Field(discriminator="kind")
]


@dataclass(frozen=True)
class WorkspaceAsset:
    id: str
    space_id: str
    sha256: str
    width: int
    height: int

    @property
    def source_path(self) -> str:
        return f"business/{self.space_id}/identity/{self.sha256}-source.webp"

    def render_version(self, crop: Crop) -> str:
        """Names one rendered picture: this source under this crop."""

        recipe = f"v1:{self.sha256}:{crop.model_dump_json()}"
        return hashlib.sha256(recipe.encode()).hexdigest()

    def render_path(self, crop: Crop) -> str:
        return f"business/{self.space_id}/identity/{self.render_version(crop)}-render.webp"


def _webp(image: Image.Image) -> bytes:
    for quality in (82, 60):
        content = encode_webp(image, quality=quality)
        if len(content) <= MAX_STORED_BYTES:
            return content
    raise InvalidImage("too_large")


def normalized_source(content: bytes, media_type: str) -> tuple[bytes, int, int]:
    def convert() -> tuple[bytes, int, int]:
        image = decode_upload(content, media_type)
        image.thumbnail((SOURCE_EDGE, SOURCE_EDGE), Image.Resampling.LANCZOS)
        return _webp(image), image.width, image.height

    return converted(convert)


def render(objects: ProfileImageObjects, asset: WorkspaceAsset, crop: Crop) -> None:
    content = objects.read(asset.source_path)
    if hashlib.sha256(content).hexdigest() != asset.sha256:
        raise InvalidImage("source_changed")

    def convert() -> bytes:
        with Image.open(io.BytesIO(content), formats=["WEBP"]) as source:
            source.load()
            return _webp(crop_square(source, crop, RENDER_EDGE))

    objects.put(asset.render_path(crop), converted(convert), OUTPUT_MEDIA_TYPE)
