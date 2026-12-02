"""Validation and conversion for person and Business identity pictures."""

from __future__ import annotations

import io
import warnings
from typing import Literal

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from pydantic import BaseModel, ConfigDict, Field

SIZE = 256
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000
MIN_SIDE = 64
MAX_ZOOM = 4
MEDIA_TYPES = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
    "image/heic": "HEIF",
    "image/heif": "HEIF",
}
UNSPECIFIED_TYPES = {"", "application/octet-stream"}
OUTPUT_MEDIA_TYPE = "image/webp"

register_heif_opener()


class Crop(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    mode: Literal["fit", "fill"] = "fill"
    zoom: float = Field(default=1, ge=1, le=MAX_ZOOM)
    x: float = Field(default=0, ge=-1, le=1)
    y: float = Field(default=0, ge=-1, le=1)


CENTERED_FILL = Crop()


class PictureTransport(BaseModel):
    edge: int
    media_types: list[str]


def picture_transport(edge: int) -> PictureTransport:
    return PictureTransport(edge=edge, media_types=list(MEDIA_TYPES))


class InvalidImage(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def decode_upload(content: bytes, media_type: str, *, min_side: int = 1) -> Image.Image:
    """Validate the transmitted bytes before decoding, and apply orientation once."""
    if len(content) > MAX_BYTES:
        raise InvalidImage("too_large")
    if media_type in UNSPECIFIED_TYPES:
        formats = list(dict.fromkeys(MEDIA_TYPES.values()))
    elif media_type in MEDIA_TYPES:
        formats = [MEDIA_TYPES[media_type]]
    else:
        raise InvalidImage("media_type")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content), formats=formats) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise InvalidImage("too_many_pixels")
                if min(source.width, source.height) < min_side:
                    raise InvalidImage("too_small")
                if getattr(source, "n_frames", 1) != 1:
                    raise InvalidImage("animated")
                source.load()
                oriented = ImageOps.exif_transpose(source)
                mode = "RGBA" if oriented.has_transparency_data else "RGB"
                return oriented.convert(mode)
    except InvalidImage:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise InvalidImage("too_many_pixels") from None
    except (OSError, ValueError, SyntaxError, RuntimeError) as error:
        raise InvalidImage("undecodable") from error


def crop_square(source: Image.Image, crop: Crop, size: int = SIZE) -> Image.Image:
    scale = (min if crop.mode == "fit" else max)(
        size / source.width, size / source.height
    ) * crop.zoom
    width, height = source.width * scale, source.height * scale
    left = (size - width) / 2 + crop.x * abs(size - width) / 2
    top = (size - height) / 2 + crop.y * abs(size - height) / 2
    return source.convert("RGBA").transform(
        (size, size),
        Image.Transform.AFFINE,
        (1 / scale, 0, -left / scale, 0, 1 / scale, -top / scale),
        Image.Resampling.BICUBIC,
    )


def encode_webp(image: Image.Image, *, quality: int) -> bytes:
    output = io.BytesIO()
    image.save(output, format="WEBP", quality=quality, exif=b"", icc_profile=b"", xmp="")
    return output.getvalue()


def square_webp(content: bytes, media_type: str, crop: Crop = CENTERED_FILL) -> bytes:
    return encode_webp(
        crop_square(decode_upload(content, media_type, min_side=MIN_SIDE), crop),
        quality=85,
    )
