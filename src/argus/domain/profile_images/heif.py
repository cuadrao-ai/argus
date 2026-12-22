"""The pixels a HEIF file makes its decoder produce, read from its item boxes.

Pillow reports the size a picture has after its crop, not the size it is coded
in. The decoder refuses coded data larger than its item declares, so the
declared sizes are the ones to check before a decode."""

from __future__ import annotations

import struct
from collections import defaultdict
from collections.abc import Iterator

#: What one image item counts for at least, whatever size it declares.
MIN_ITEM_PIXELS = 64 * 64


def _boxes(data: memoryview) -> Iterator[tuple[bytes, memoryview]]:
    while len(data) >= 8:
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


class _Items:
    """Each image item's largest declared size, and the items it is made of."""

    def __init__(self, content: bytes) -> None:
        self.pixels: dict[int, int] = {}
        self.parts: defaultdict[int, list[int]] = defaultdict(list)
        for kind, meta in _boxes(memoryview(content)):
            if kind != b"meta":
                continue
            for name, box in _boxes(meta[4:]):
                if name == b"iinf":
                    self._read_types(box)
                elif name == b"iprp":
                    self._read_sizes(box)
                elif name == b"iref":
                    self._read_parts(box)

    def _read_types(self, box: memoryview) -> None:
        for _, entry in _boxes(box[8 if box[0] else 6 :]):
            # An overlay draws on a canvas of a size no property declares.
            if entry[0] >= 2 and entry[8 if entry[0] == 2 else 10 :][:4] == b"iovl":
                raise ValueError("overlay image")

    def _read_sizes(self, box: memoryview) -> None:
        children = list(_boxes(box))
        sizes = []
        for _, properties in (child for child in children if child[0] == b"ipco"):
            for kind, value in _boxes(properties):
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
                for _ in range(linked):
                    place = struct.unpack_from(index, links, at)[0] & mask
                    at += struct.calcsize(index)
                    if 0 < place <= len(sizes) and sizes[place - 1]:
                        self.pixels[item_id] = max(
                            self.pixels.get(item_id, 0), sizes[place - 1]
                        )

    def _read_parts(self, box: memoryview) -> None:
        kind = "H" if box[0] == 0 else "I"
        for name, reference in _boxes(box[4:]):
            if name == b"dimg":
                item_id, count = struct.unpack_from(f">{kind}H", reference)
                self.parts[item_id].extend(
                    struct.unpack_from(
                        f">{count}{kind}", reference, struct.calcsize(f">{kind}H")
                    )
                )


def declared_pixels(content: bytes, most: int) -> tuple[int, int]:
    """The largest image item, and all of them together with an item counted
    each time another is made of it. The count stops once it passes ``most``."""

    try:
        items = _Items(content)
    except (struct.error, IndexError) as error:
        raise ValueError("damaged item boxes") from error
    used = {part for parts in items.parts.values() for part in parts}
    pending = [
        item for item in items.pixels.keys() | items.parts.keys() if item not in used
    ]
    largest = max(items.pixels.values(), default=0)
    total = sum(items.pixels.get(item, 0) for item in pending)
    while pending and total <= most:
        for part in items.parts.get(pending.pop(), ()):
            if part not in items.pixels:
                raise ValueError("image item without a size")
            total += max(items.pixels[part], MIN_ITEM_PIXELS)
            if total > most:
                break
            pending.append(part)
    return largest, total
