"""A picture is measured by what its decoder produces, and its metadata is capped."""

from __future__ import annotations

import io
import struct
import zlib
from collections.abc import Callable
from dataclasses import replace

import pytest
from argus.domain.profile_images import images
from argus.domain.profile_images.images import InvalidImage, decode_upload, square_webp
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from pillow_heif.heif import BaseImage

from tests.peak_memory import peak_memory
from tests.profile_images.heif_files import (
    Item,
    coded,
    declares,
    grid,
    heif,
    overlay,
    shows_only,
)
from tests.profile_images.pictures import BLUE, RED, halves

SMALL_LIMIT = 100_000


def _reason(content: bytes, media_type: str) -> str:
    with pytest.raises(InvalidImage) as refused:
        square_webp(content, media_type)
    return refused.value.reason


@pytest.mark.parametrize(
    "content,reason",
    [
        pytest.param(
            heif(coded(512, shows_only(128, 128))), "too_many_pixels", id="cropped"
        ),
        pytest.param(
            heif(
                Item(b"iden", b"", (declares(512, 512), shows_only(128, 128)), (2,)),
                coded(512),
            ),
            "too_many_pixels",
            id="cropped-copy",
        ),
        pytest.param(
            heif(grid(128, 128, 1, 1, (2,)), coded(512)), "too_many_pixels", id="tile"
        ),
        pytest.param(
            heif(grid(256, 256, 8, 8, (2,) * 64), coded(256)),
            "too_many_pixels",
            id="repeated-tile",
        ),
        pytest.param(
            heif(
                grid(256, 256, 4, 4, (2,) * 16),
                grid(256, 256, 4, 4, (3,) * 16),
                coded(64),
            ),
            "too_many_pixels",
            id="tiles-of-tiles",
        ),
        pytest.param(
            heif(coded(128, declares(512, 512))), "too_many_pixels", id="two-sizes"
        ),
        pytest.param(
            heif(
                Item(b"iden", b"", (declares(128, 128),), (2,)),
                coded(128, declared=False),
            ),
            "undecodable",
            id="part-without-size",
        ),
        pytest.param(
            heif(overlay(3000, 3000, 128, 2), coded(128)), "undecodable", id="overlay"
        ),
    ],
)
def test_a_heif_picture_over_the_ceiling_is_refused_before_decoding(
    monkeypatch: pytest.MonkeyPatch, content: bytes, reason: str
) -> None:
    decoded = []
    monkeypatch.setattr(BaseImage, "load", lambda self: decoded.append(self))
    monkeypatch.setattr(images, "MAX_PIXELS", SMALL_LIMIT)
    monkeypatch.setattr(images, "MAX_CODED_PIXELS", SMALL_LIMIT)
    monkeypatch.setattr(images, "MAX_DECODED_PIXELS", 6 * SMALL_LIMIT)
    assert _reason(content, "image/heic") == reason
    assert not decoded


def _phone_picture(width: int, height: int) -> bytes:
    """A camera picture as phones store it: 512 px tiles, a gain map and five
    mattes, every item with its own number."""

    columns, rows = -(-width // 512), -(-height // 512)
    tile = coded(512)
    tiles = tuple(range(2, 2 + columns * rows))
    beside = Item(b"hvc1", tile.payload, (declares(width // 2, height // 2),))
    return heif(
        grid(width, height, columns, rows, tiles), *[tile] * len(tiles), *[beside] * 6
    )


@pytest.mark.parametrize("size", [(4032, 3024), (3024, 4032), (5712, 4284)])
def test_a_phone_picture_at_full_camera_size_is_accepted(size: tuple[int, int]) -> None:
    assert decode_upload(_phone_picture(*size), "image/heic").size == size


def test_a_phone_picture_over_the_pixel_ceiling_keeps_its_reason() -> None:
    assert _reason(_phone_picture(8064, 6048), "image/heic") == "too_many_pixels"


LOOP = (
    Item(b"grid", b"", (declares(128, 128),), (4, 1)),
    Item(b"grid", b"", (declares(128, 128),), (3,)),
)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(
            heif(grid(128, 128, 1, 1, (2,)), coded(128), *LOOP), id="items-of-each-other"
        ),
        pytest.param(heif(coded(128), replace(coded(128), reads=30)), id="shared-ranges"),
        pytest.param(
            heif(replace(coded(256), payload=coded(256).payload[:20])), id="cut-short"
        ),
        pytest.param(heif(coded(128))[:200], id="cut-in-its-boxes"),
    ],
)
def test_a_heif_picture_with_damaged_items_is_refused(content: bytes) -> None:
    assert _reason(content, "image/heic") == "undecodable"


def test_a_heif_item_used_many_times_is_refused_before_it_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def opened(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("opened")

    monkeypatch.setattr(images.Image, "open", opened)
    tile = coded(512)
    detailed = replace(tile, payload=tile.payload + bytes(2_000_000))
    content = heif(grid(2048, 2048, 5, 5, (2,) * 25), detailed)
    assert _reason(content, "image/heic") == "undecodable"


def test_a_cropped_heif_picture_under_the_ceiling_is_accepted() -> None:
    content = heif(coded(512, shows_only(128, 128)))
    assert decode_upload(content, "image/heic").size == (128, 128)


def _exif(size: int, *, orientation: int = 6) -> bytes:
    """An orientation and one long list of fractions."""

    count = size // 8
    return (
        b"II*\0"
        + struct.pack("<LH", 8, 2)
        + struct.pack("<HHLHH", 0x0112, 3, 1, orientation, 0)
        + struct.pack("<HHLL", 0x011A, 5, count, 38)
        + bytes(4)
        + struct.pack("<LL", 1, 1) * count
    )


def _png(exif: bytes) -> bytes:
    output = io.BytesIO()
    halves().save(output, format="PNG")
    content = output.getvalue()
    chunk = b"eXIf" + exif
    # The header chunk ends at byte 33.
    return (
        content[:33]
        + struct.pack(">I", len(exif))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + content[33:]
    )


def _jpeg(exif: bytes) -> bytes:
    output = io.BytesIO()
    halves().save(output, format="JPEG", quality=90)
    content = output.getvalue()
    # Without the JFIF segment Pillow looks for the resolution in the EXIF.
    (jfif,) = struct.unpack_from(">H", content, 4)
    segments = b"".join(
        b"\xff\xe1" + struct.pack(">H", 8 + len(part)) + b"Exif\0\0" + part
        for part in (exif[at : at + 65_000] for at in range(0, len(exif), 65_000))
    )
    return content[:2] + segments + content[4 + jfif :]


def _png_text(exif: bytes) -> bytes:
    """EXIF as some picture programs store it, in a text chunk."""

    info = PngInfo()
    info.add_text("Raw profile type exif", f"\nexif\n{len(exif):8}\n{exif.hex()}\n")
    output = io.BytesIO()
    halves().save(output, format="PNG", pnginfo=info)
    return output.getvalue()


def _webp(exif: bytes) -> bytes:
    output = io.BytesIO()
    halves().save(output, format="WEBP", lossless=True, exif=b"Exif\0\0" + exif)
    return output.getvalue()


FORMATS = pytest.mark.parametrize(
    "build,media_type",
    [
        (_png, "image/png"),
        (_png_text, "image/png"),
        (_jpeg, "image/jpeg"),
        (_webp, "image/webp"),
    ],
)


@FORMATS
def test_metadata_over_its_limit_is_refused_without_reading_it(
    build: Callable[[bytes], bytes], media_type: str
) -> None:
    content = build(_exif(4 * images.MAX_EXIF_BYTES))
    peak = peak_memory(lambda: _reason(content, media_type))
    assert _reason(content, media_type) == "undecodable"
    assert peak < 6 * len(content)


@FORMATS
def test_long_metadata_still_gives_the_orientation(
    build: Callable[[bytes], bytes], media_type: str
) -> None:
    stored = Image.open(io.BytesIO(square_webp(build(_exif(600_000)), media_type)))
    # Orientation 6 turns the left (red) half into the top.
    for at, color in (((128, 10), RED), ((128, 245), BLUE)):
        pixel = stored.convert("RGB").getpixel(at)
        assert all(abs(a - b) <= 24 for a, b in zip(pixel, color, strict=True))
