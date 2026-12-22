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
    box,
    coded,
    declares,
    full,
    grid,
    heif,
    overlay,
    shows_only,
    unit,
)
from tests.profile_images.pictures import BLUE, RED, halves

SMALL_LIMIT = 100_000


def _reason(content: bytes, media_type: str) -> str:
    with pytest.raises(InvalidImage) as refused:
        square_webp(content, media_type)
    return refused.value.reason


def _many_slices(item: Item, count: int) -> Item:
    later = unit(
        bytes([item.payload[4], item.payload[5], item.payload[6] & 0x7F]) + bytes(9)
    )
    return replace(item, payload=item.payload + later * count)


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
            heif(coded(512, shows_only(128, 128), declared=False)),
            "undecodable",
            id="picture-without-size",
        ),
        pytest.param(
            heif(coded(128), coded(512, declared=False, alpha_of=1)),
            "undecodable",
            id="alpha-without-size",
        ),
        pytest.param(
            heif(grid(128, 128, 8, 8, (2,) * 64), coded(16), coded(64, alpha_of=2)),
            "too_many_pixels",
            id="alpha-of-a-repeated-tile",
        ),
        pytest.param(
            heif(
                grid(128, 128, 8, 8, (2,) * 64),
                replace(
                    coded(16), properties=(*coded(16).properties[:1], declares(1, 9000))
                ),
            ),
            "too_many_pixels",
            id="thin-tiles",
        ),
        pytest.param(
            heif(coded(192, *[box(b"irot", b"\1")] * 9)), "too_many_pixels", id="turns"
        ),
        pytest.param(heif(_many_slices(coded(128), 10)), "too_many_pixels", id="slices"),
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


def _opened(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("opened")


def _more_pictures(item: Item) -> Item:
    return replace(item, payload=item.payload * 2)


def _picture_in_settings(settings: bytes) -> bytes:
    data = coded(128).payload[4:]
    count = settings[8 + 22] + 1
    array = struct.pack(">BHH", 39, 1, len(data)) + data
    return box(b"hvcC", settings[8:30], bytes([count]), settings[31:], array)


def _twice(whole: bytes) -> bytes:
    return whole * 2


def _longer_reference(whole: bytes) -> bytes:
    """One reference that takes the next one into its own length."""

    first = struct.pack(">I4sHHH", len(whole) + 2, b"thmb", 2, 1, 1)
    return full(b"iref", first, whole[12:])


def _second_entry(whole: bytes) -> bytes:
    """Another line for item 1, where the reader and the decoder could differ."""

    (count,) = struct.unpack_from(">I", whole, 12)
    return full(b"ipma", struct.pack(">I", count + 1), whole[16:], b"\0\1\1\2")


def _frames(count: int) -> bytes:
    table = full(b"stsz", struct.pack(">II", 1, count))
    for name in (b"stbl", b"minf", b"mdia", b"trak", b"moov"):
        table = box(name, table)
    return table


def _with_alpha(**edits: Callable[[bytes], bytes]) -> bytes:
    return heif(coded(128), coded(128, alpha_of=1), **edits)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(
            _with_alpha(ftyp=lambda whole: whole + struct.pack(">I", 4)), id="short-step"
        ),
        pytest.param(
            _with_alpha(ftyp=lambda whole: whole + box(b"mini", bytes(40))), id="mini"
        ),
        pytest.param(
            _with_alpha(ftyp=lambda whole: whole + _frames(120_000)), id="many-frames"
        ),
        *(
            pytest.param(_with_alpha(**{name: _twice}), id=f"two-{name}")
            for name in ("meta", "iinf", "iloc", "iprp", "ipco", "iref")
        ),
        pytest.param(_with_alpha(iref=_longer_reference), id="longer-reference"),
        pytest.param(
            _with_alpha(iref=lambda whole: whole.replace(b"auxl", b"uuid")),
            id="named-reference",
        ),
        pytest.param(_with_alpha(ipma=_second_entry), id="item-linked-twice"),
        pytest.param(
            _with_alpha(
                iinf=lambda whole: whole.replace(b"\0\2\0\0hvc1", b"\0\1\0\0hvc1")
            ),
            id="item-listed-twice",
        ),
        pytest.param(
            _with_alpha(iloc=lambda whole: whole[:12] + b"\x42" + whole[13:]),
            id="other-number-size",
        ),
        pytest.param(
            heif(
                coded(128),
                coded(512, declared=False, alpha_of=1),
                ftyp=lambda whole: (
                    whole + box(b"iprp", full(b"ipma", b"\0\0\0\1\0\2\1\2"))
                ),
            ),
            id="size-outside-the-picture",
        ),
        pytest.param(heif(_more_pictures(coded(128))), id="more-pictures"),
        pytest.param(
            heif(coded(128, settings=_picture_in_settings)), id="picture-in-settings"
        ),
    ],
)
def test_a_heif_picture_the_reader_cannot_measure_is_refused_before_it_is_opened(
    monkeypatch: pytest.MonkeyPatch, content: bytes
) -> None:
    monkeypatch.setattr(images.Image, "open", _opened)
    assert _reason(content, "image/heic") == "undecodable"


def _phone_picture(width: int, height: int) -> bytes:
    """A camera picture as phones store it: 512 px tiles, a gain map, five mattes, a
    tone map made of the picture and its gain map, and two items of metadata, every
    item with its own number."""

    columns, rows = -(-width // 512), -(-height // 512)
    tile = coded(512)
    tiles = tuple(range(2, 2 + columns * rows))
    beside = Item(b"hvc1", tile.payload, (declares(width // 2, height // 2),))
    tone = Item(b"tmap", bytes(62), (declares(width, height),), (1, tiles[-1] + 1))
    return heif(
        grid(width, height, columns, rows, tiles),
        *[tile] * len(tiles),
        *[beside] * 6,
        tone,
        Item(b"Exif", bytes(4) + b"Exif\0\0" + _exif(8, orientation=1), ()),
        Item(b"mime", b"<x/>", ()),
    )


@pytest.mark.parametrize("size", [(4032, 3024), (3024, 4032), (5712, 4284)])
def test_a_phone_picture_at_full_camera_size_is_accepted(size: tuple[int, int]) -> None:
    assert decode_upload(_phone_picture(*size), "image/heic").size == size


@pytest.mark.parametrize("kind", [b"Exif", b"mime", b"uri ", b"tmap", b"rgan", b"new1"])
def test_a_heif_item_that_is_not_an_image_needs_no_size(kind: bytes) -> None:
    content = heif(coded(128), Item(kind, bytes(20), ()))
    assert decode_upload(content, "image/heic").size == (128, 128)


def _one_box_for_each(whole: bytes) -> bytes:
    """The links of items 1 and 2, in a box of their own."""

    second = 16 + 3 + whole[18]
    return b"".join(
        full(b"ipma", struct.pack(">I", 1), links)
        for links in (whole[16:second], whole[second:])
    )


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(_with_alpha(ipma=_one_box_for_each), id="links-in-two-boxes"),
        pytest.param(_with_alpha() + b"a trailer a program adds", id="longer-file"),
    ],
)
def test_a_heif_picture_written_in_another_way_is_accepted(content: bytes) -> None:
    assert decode_upload(content, "image/heic").mode == "RGBA"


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


def test_a_heif_item_used_many_times_is_refused_before_decoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tile = coded(512)
    detailed = replace(tile, payload=tile.payload + unit(b"\x4e\1" + bytes(2_000_000)))
    content = heif(grid(2048, 2048, 5, 5, (2,) * 25), detailed)
    monkeypatch.setattr(BaseImage, "load", _opened)
    assert _reason(content, "image/heic") == "too_many_pixels"


def test_a_cropped_heif_picture_under_the_ceiling_is_accepted() -> None:
    content = heif(coded(512, shows_only(128, 128)))
    assert decode_upload(content, "image/heic").size == (128, 128)


def _exif(size: int, *, orientation: int = 6, tag: int = 0x011A, kind: int = 5) -> bytes:
    """An orientation and one more entry: a list of fractions, unless ``kind`` says
    another."""

    count = size // 8
    return (
        b"II*\0"
        + struct.pack("<LH", 8, 2)
        + struct.pack("<HHLHH", 0x0112, 3, 1, orientation, 0)
        + struct.pack("<HHLL", tag, kind, count, 38)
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


@pytest.mark.parametrize(
    "tag,kind",
    [
        pytest.param(0x010F, 5, id="maker-as-a-fraction"),
        pytest.param(0x011A, 2, id="resolution-as-text"),
        pytest.param(0x0100, 5, id="width-as-a-fraction"),
    ],
)
@pytest.mark.parametrize(
    "picture,media_type",
    [
        (_jpeg, "image/jpeg"),
        (_png, "image/png"),
        (_png_text, "image/png"),
        (_webp, "image/webp"),
    ],
)
def test_metadata_of_another_kind_is_refused_as_undecodable(
    picture: Callable[[bytes], bytes], media_type: str, tag: int, kind: int
) -> None:
    assert _reason(picture(_exif(8, tag=tag, kind=kind)), media_type) == "undecodable"
