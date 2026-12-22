"""HEIF files built box by box, so a test can choose what each item declares."""

from __future__ import annotations

import io
import struct
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image
from pillow_heif import from_pillow


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def full(kind: bytes, *parts: bytes, version: int = 0, flags: int = 0) -> bytes:
    return box(kind, struct.pack(">I", version << 24 | flags), *parts)


def _find(data: bytes, kind: bytes) -> bytes:
    at = data.index(kind) - 4
    (size,) = struct.unpack_from(">I", data, at)
    return data[at : at + size]


@dataclass(frozen=True)
class Item:
    kind: bytes
    payload: bytes
    #: Whole property boxes, such as the size the item declares.
    properties: tuple[bytes, ...]
    #: The items this one is made of, by their place in the file, from 1.
    parts: tuple[int, ...] = ()
    #: How many times the item takes its bytes from the same place.
    reads: int = 1
    #: The item this one is the transparency of.
    alpha_of: int = 0


def declares(width: int, height: int) -> bytes:
    return full(b"ispe", struct.pack(">II", width, height))


def shows_only(width: int, height: int) -> bytes:
    return box(b"clap", struct.pack(">IIIIiIiI", width, 1, height, 1, 0, 1, 0, 1))


def reference(kind: bytes, item: int, *others: int) -> bytes:
    return box(kind, struct.pack(f">HH{len(others)}H", item, len(others), *others))


def unit(data: bytes) -> bytes:
    """Coded data goes in units, each after its length."""

    return struct.pack(">I", len(data)) + data


def coded(
    side: int,
    *properties: bytes,
    declared: bool = True,
    alpha_of: int = 0,
    settings: Callable[[bytes], bytes] = bytes,
) -> Item:
    output = io.BytesIO()
    from_pillow(Image.new("RGB", (side, side), "white")).save(output, quality=20)
    data = output.getvalue()
    size = (declares(side, side),) if declared else ()
    alpha = (full(b"auxC", b"urn:mpeg:hevc:2015:auxid:1\0"),) if alpha_of else ()
    return Item(
        b"hvc1",
        _find(data, b"mdat")[8:],
        (settings(_find(data, b"hvcC")), *size, *alpha, *properties),
        alpha_of=alpha_of,
    )


def grid(
    width: int, height: int, columns: int, rows: int, parts: tuple[int, ...]
) -> Item:
    layout = struct.pack(">BBBBHH", 0, 0, rows - 1, columns - 1, width, height)
    return Item(b"grid", layout, (declares(width, height),), parts)


def overlay(width: int, height: int, declared: int, part: int) -> Item:
    canvas = struct.pack(">BB4HHHhh", 0, 0, 0, 0, 0, 65535, width, height, 0, 0)
    return Item(b"iovl", canvas, (declares(declared, declared),), (part,))


def heif(*items: Item, **edits: Callable[[bytes], bytes]) -> bytes:
    """The first item is the picture; the others are hidden. An edit changes the
    box it is named after, and may add boxes beside it."""

    def edited(whole: bytes) -> bytes:
        change = edits.get(whole[4:8].decode())
        return change(whole) if change else whole

    entries, links, references, properties = [], [], [], []
    for number, item in enumerate(items, 1):
        hidden = int(number > 1)
        entry = struct.pack(">HH4s", number, 0, item.kind) + b"\0"
        entries.append(full(b"infe", entry, version=2, flags=hidden))
        links.append(struct.pack(">HB", number, len(item.properties)))
        for prop in item.properties:
            if prop not in properties:
                properties.append(prop)
            links.append(bytes([0x80 | properties.index(prop) + 1]))
        if item.parts:
            references.append(reference(b"dimg", number, *item.parts))
        if item.alpha_of:
            references.append(reference(b"auxl", number, item.alpha_of))
    count = struct.pack(">H", len(items))

    def meta(start: int) -> bytes:
        places = []
        for number, item in enumerate(items, 1):
            place = struct.pack(">II", start, len(item.payload))
            places.append(struct.pack(">HHH", number, 0, item.reads) + place * item.reads)
            start += len(item.payload)
        properties_of_items = box(
            b"iprp",
            edited(box(b"ipco", *properties)),
            edited(full(b"ipma", struct.pack(">I", len(items)), *links)),
        )
        return edited(
            full(
                b"meta",
                full(b"hdlr", bytes(4) + b"pict" + bytes(13)),
                full(b"pitm", struct.pack(">H", 1)),
                edited(full(b"iinf", count, *entries)),
                edited(full(b"iloc", b"\x44\x00", count, *places)),
                edited(properties_of_items),
                edited(full(b"iref", *references)) if references else b"",
            )
        )

    brand = edited(box(b"ftyp", b"heic", bytes(4), b"mif1heic"))
    start = len(brand) + len(meta(0)) + 8
    return brand + meta(start) + box(b"mdat", *(item.payload for item in items))
