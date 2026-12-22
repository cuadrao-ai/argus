"""The pixels a HEIF file makes its decoder produce, read from its item boxes.

Pillow reports the size a picture has after its crop, not the size it is coded
in. The decoder refuses coded data larger than its item declares, so the
declared sizes are the ones to check before a decode."""

from __future__ import annotations

import struct
from collections import defaultdict
from collections.abc import Iterator
from typing import NamedTuple

#: What one image item counts for at least, whatever size it declares.
MIN_ITEM_PIXELS = 64 * 64
#: Boxes, properties and ranges in one file. A 24 megapixel picture has about 650.
MAX_ENTRIES = 50_000
#: Coded bytes to decode, with an item counted each time it is used. Camera files
#: use each item once, so this is four times the largest upload.
MAX_CODED_BYTES = 40 * 1024 * 1024


class _Items:
    """Each image item's largest declared size, and the items it is made of."""

    def __init__(self, content: bytes) -> None:
        self.pixels: dict[int, int] = {}
        #: Bytes that each item takes from the file.
        self.stored: defaultdict[int, int] = defaultdict(int)
        self._entries = 0
        self.parts: defaultdict[int, list[int]] = defaultdict(list)
        for kind, meta in self._boxes(memoryview(content)):
            if kind != b"meta":
                continue
            for name, box in self._boxes(meta[4:]):
                if name == b"iinf":
                    self._read_types(box)
                elif name == b"iprp":
                    self._read_sizes(box)
                elif name == b"iref":
                    self._read_parts(box)
                elif name == b"iloc":
                    self._read_ranges(box)

    def _count(self, entries: int) -> None:
        self._entries += entries
        if self._entries > MAX_ENTRIES:
            raise ValueError("too many entries")

    def _boxes(self, data: memoryview) -> Iterator[tuple[bytes, memoryview]]:
        while len(data) >= 8:
            self._count(1)
            size, kind = struct.unpack_from(">I4s", data)
            header = 8
            if size == 0:
                size = len(data)
            elif size == 1:
                (size,) = struct.unpack_from(">Q", data, 8)
                header = 16
            if size < header:
                return
            yield kind, data[header:size]
            data = data[size:]

    def _read_types(self, box: memoryview) -> None:
        for _, entry in self._boxes(box[8 if box[0] else 6 :]):
            # An overlay draws on a canvas of a size no property declares.
            if entry[0] >= 2 and entry[8 if entry[0] == 2 else 10 :][:4] == b"iovl":
                raise ValueError("overlay image")

    def _read_sizes(self, box: memoryview) -> None:
        children = list(self._boxes(box))
        sizes = []
        for _, properties in (child for child in children if child[0] == b"ipco"):
            for kind, value in self._boxes(properties):
                width, height = (
                    struct.unpack_from(">II", value, 4) if kind == b"ispe" else (0, 0)
                )
                sizes.append(width * height)
        for _, links in (child for child in children if child[0] == b"ipma"):
            item = ">HB" if links[0] == 0 else ">IB"
            index, mask = (">H", 0x7FFF) if links[3] & 1 else (">B", 0x7F)
            (count,) = struct.unpack_from(">I", links, 4)
            at = 8
            for _ in range(count):
                item_id, linked = struct.unpack_from(item, links, at)
                at += struct.calcsize(item)
                self._count(1 + linked)
                for _ in range(linked):
                    place = struct.unpack_from(index, links, at)[0] & mask
                    at += struct.calcsize(index)
                    if 0 < place <= len(sizes) and sizes[place - 1]:
                        self.pixels[item_id] = max(
                            self.pixels.get(item_id, 0), sizes[place - 1]
                        )

    def _read_parts(self, box: memoryview) -> None:
        kind = "H" if box[0] == 0 else "I"
        for name, reference in self._boxes(box[4:]):
            if name == b"dimg":
                item_id, count = struct.unpack_from(f">{kind}H", reference)
                self._count(count)
                self.parts[item_id].extend(
                    struct.unpack_from(
                        f">{count}{kind}", reference, struct.calcsize(f">{kind}H")
                    )
                )

    def _read_ranges(self, box: memoryview) -> None:
        version = box[0]
        wide = 4 if version == 2 else 2
        offset, length = box[4] >> 4, box[4] & 15
        base, index = box[5] >> 4, box[5] & 15 if version else 0

        def number(at: int, size: int) -> int:
            if at + size > len(box):
                raise ValueError("damaged item ranges")
            return int.from_bytes(box[at : at + size])

        at = 6 + wide
        for _ in range(number(6, wide)):
            item_id = number(at, wide)
            at += wide + (2 if version else 0) + 2 + base
            extents = number(at, 2)
            at += 2
            self._count(1 + extents)
            for _ in range(extents):
                at += index + offset
                self.stored[item_id] += number(at, length)
                at += length


class Declared(NamedTuple):
    largest: int
    total: int


def declared_pixels(content: bytes, most: int) -> Declared:
    """The largest image item, and all of them together with an item counted
    each time another is made of it. The count stops once it passes ``most``.
    Items that do not fit in the file, or that are made of each other, are
    refused."""

    try:
        items = _Items(content)
    except (struct.error, IndexError) as error:
        raise ValueError("damaged item boxes") from error
    if sum(items.stored.values()) > len(content):
        raise ValueError("items take more bytes than the file holds")
    known = items.pixels.keys() | items.parts.keys()
    used = {part for parts in items.parts.values() for part in parts}
    pending = list(known - used)
    reached = set(pending)
    largest = max(items.pixels.values(), default=0)
    total = sum(items.pixels.get(item, 0) for item in pending)
    coded = sum(items.stored[item] for item in pending)
    while pending and total <= most:
        for part in items.parts.get(pending.pop(), ()):
            if part not in items.pixels:
                raise ValueError("image item without a size")
            total += max(items.pixels[part], MIN_ITEM_PIXELS)
            coded += items.stored[part]
            if coded > MAX_CODED_BYTES:
                raise ValueError("items read too many times")
            if total > most:
                break
            pending.append(part)
            reached.add(part)
    if total <= most and reached != known:
        raise ValueError("image items made of each other")
    return Declared(largest, total)
