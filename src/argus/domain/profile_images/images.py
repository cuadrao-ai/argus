"""Validation and conversion for person and Business identity pictures."""

from __future__ import annotations

import asyncio
import io
import re
import threading
import warnings
from collections.abc import Callable
from typing import Literal, TypeVar

from loguru import logger
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from pydantic import BaseModel, ConfigDict, Field

from argus.domain.profile_images.heif import declared_pixels
from argus.domain.profile_images.objects import ProfileImageStorageUnavailable

SIZE = 256
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000
#: A HEIF picture is coded in whole blocks, a little larger than it is shown.
MAX_CODED_PIXELS = MAX_PIXELS + MAX_PIXELS // 8
#: A phone stores one HEIF picture as tiles, with a gain map and mattes beside it.
MAX_DECODED_PIXELS = 14 * MAX_PIXELS
#: Coded bytes take their part of it: four times the largest upload is all of it.
CODED_BYTE_PIXELS = MAX_DECODED_PIXELS // (4 * MAX_BYTES)
#: A JPEG has its EXIF in segments of up to 64 KB, all read while it is opened.
MAX_EXIF_BYTES = 1024 * 1024
_JPEG_SEGMENT_BYTES = 65_533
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
#: Pictures the API process decodes and encodes at once. One at ``MAX_PIXELS``
#: peaks near 200 MB while it converts: two let a small picture pass a large
#: one and keep that memory, and the CPU it takes, bounded.
CONVERSIONS = 2
#: How long a save waits for a conversion before it is refused as busy.
CONVERSION_WAIT_SECONDS = 2.0
_conversions = threading.BoundedSemaphore(CONVERSIONS)
T = TypeVar("T")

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


class ConversionsBusy(ProfileImageStorageUnavailable):
    """Every conversion stayed taken for the whole wait; retrying may succeed."""


def converted(convert: Callable[[], T]) -> T:
    """Run one picture's decode and encode within the ``CONVERSIONS`` limit.

    Pillow releases the GIL while it decodes and encodes, so on a worker
    thread a conversion leaves the event loop free. On the loop it would stall
    every request, so it is refused there.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("a picture conversion must run off the event loop")
    if not _conversions.acquire(timeout=CONVERSION_WAIT_SECONDS):
        logger.warning("picture_conversions_busy limit={}", CONVERSIONS)
        raise ConversionsBusy("picture_conversions_busy")
    try:
        return convert()
    finally:
        _conversions.release()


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
    jpeg = content if content[:2] == b"\xff\xd8" else b""
    if len(re.findall(rb"Exif\0\0", jpeg)) * _JPEG_SEGMENT_BYTES > MAX_EXIF_BYTES:
        raise InvalidImage("undecodable")
    try:
        # Pillow reads all the metadata of a HEIF file while it opens it.
        heif = content[4:8] == b"ftyp"
        largest, total = declared_pixels(content, CODED_BYTE_PIXELS) if heif else (0, 0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content), formats=formats) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise InvalidImage("too_many_pixels")
                if min(source.width, source.height) < min_side:
                    raise InvalidImage("too_small")
                if getattr(source, "n_frames", 1) != 1:
                    raise InvalidImage("animated")
                if largest > MAX_CODED_PIXELS or total > MAX_DECODED_PIXELS:
                    raise InvalidImage("too_many_pixels")
                source.load()
                # A PNG may hold its EXIF as text, two characters for each byte.
                exif = len(source.info.get("exif") or b"")
                exif_text = len(source.info.get("Raw profile type exif") or "")
                if max(exif, exif_text // 2) > MAX_EXIF_BYTES:
                    raise InvalidImage("undecodable")
                oriented = ImageOps.exif_transpose(source)
                mode = "RGBA" if oriented.has_transparency_data else "RGB"
                return oriented if oriented.mode == mode else oriented.convert(mode)
    except InvalidImage:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise InvalidImage("too_many_pixels") from None
    except Exception as error:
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
    return converted(
        lambda: encode_webp(
            crop_square(decode_upload(content, media_type, min_side=MIN_SIDE), crop),
            quality=85,
        )
    )
