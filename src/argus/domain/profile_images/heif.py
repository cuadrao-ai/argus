"""The work a HEIF file gives its decoder, read from its boxes before it is opened.

Pillow gives the size after the crop, so the sizes the items declare are checked: the
decoder refuses coded data larger than those. What cannot be measured is refused."""

from __future__ import annotations

import io
from collections import Counter, defaultdict
from collections.abc import Iterator
from graphlib import TopologicalSorter

#: How far the decoder lets each side of the coded data pass the declared one.
MARGIN = 64
#: Each further slice of a picture counts as a strip of it this wide.
SLICE_WIDTH = 512
#: In the first byte of a coded unit: a setting or a note, not a part of a picture.
NOT_A_SLICE = 0x40
#: Numbers read from one file. A 24 megapixel picture has about 2,000.
MAX_NUMBERS = 100_000
#: The items the decoder turns into pixels. It reads others, such as Exif, as data.
IMAGES = {b"hvc1", b"grid", b"iden", b"mski"}


class _Items:
    """What each item is, its size, its work in pixels and the items it uses."""

    def __init__(self, content: bytes, byte_pixels: int) -> None:
        self.kinds: dict[int, bytes] = {}
        self.sizes: defaultdict[int, tuple[int, int]] = defaultdict(lambda: (0, 0))
        self.work: Counter[int] = Counter()
        self.parts: defaultdict[int, list[int]] = defaultdict(list)
        self._byte_pixels = byte_pixels
        self._numbers = 0
        file = self._inside(memoryview(content), top=True)
        if file[b"mini"]:
            raise ValueError("short form")
        # The decoder makes a record of each frame, also of those with no data.
        for sizes in b"".join(file[b"moov"]).split(b"stsz")[1:]:
            self._numbers += int.from_bytes(sizes[8:12])
        # There may be one of each. The decoder does not always take the first of two.
        (meta,) = file[b"meta"]
        inside = self._inside(meta[4:])
        (kinds,), (links,), (places,) = inside[b"iinf"], inside[b"iprp"], inside[b"iloc"]
        (references,), (idat,) = inside[b"iref"] or [bytes(4)], inside[b"idat"] or [b""]
        self._read_kinds(kinds)
        self._read_properties(self._inside(links))
        self._read_references(references)
        self._read_data(io.BytesIO(places), {0: content, 1: idat})

    def _take(self, data: io.BytesIO, size: int) -> int:
        self._numbers += 1
        number = data.read(size)
        if len(number) != size or self._numbers > MAX_NUMBERS:
            raise ValueError("box cut short, or too many numbers")
        return int.from_bytes(number)

    def _boxes(self, data: memoryview, top: bool = False) -> Iterator[tuple]:
        while len(data) >= 8:
            head = io.BytesIO(data[:16])
            size, kind = self._take(head, 4), head.read(4)
            size = self._take(head, 8) if size == 1 else size or len(data)
            # Nothing can follow the last box of a file, whatever length it gives.
            if top and size > len(data):
                return
            if not head.tell() <= size <= len(data):
                raise ValueError("box of another size")
            yield kind, data[head.tell() : size]
            data = data[size:]

    def _inside(self, data: memoryview, top: bool = False) -> dict[bytes, list]:
        found = defaultdict(list)
        for kind, box in self._boxes(data, top):
            found[kind].append(box)
        return found

    def _read_kinds(self, box: memoryview) -> None:
        for _, entry in self._boxes(box[8 if any(box[:1]) else 6 :]):
            at = 8 if entry[:1] == b"\2" else 10
            item, kind = int.from_bytes(entry[4 : at - 2]), bytes(entry[at : at + 4])
            # An overlay draws on a canvas of a size no property declares.
            if item in self.kinds or kind == b"iovl":
                raise ValueError("item listed twice, or an overlay")
            self.kinds[item] = kind if bytes(entry[:1]) > b"\1" else b""

    def _read_properties(self, inside: dict[bytes, list]) -> None:
        (box,) = inside[b"ipco"]
        properties = list(self._boxes(box))
        for links in map(io.BytesIO, inside[b"ipma"]):
            wide = 4 if self._take(links, 1) else 2
            index = 2 if self._take(links, 3) & 1 else 1
            for _ in range(self._take(links, 4)):
                item, width, height, passes = self._take(links, wide), 0, 0, 1
                if item in self.sizes:
                    raise ValueError("item linked twice")
                for _ in range(self._take(links, 1)):
                    place = self._take(links, index) & (0x80 << 8 * (index - 1)) - 1
                    for kind, value in properties[place - 1 : place]:
                        # Every image that has a property gets a copy of it.
                        self._numbers += len(value) // 4096
                        passes += kind in (b"irot", b"imir", b"clap")
                        if kind == b"hvcC":
                            self.work[item] += len(value) * self._byte_pixels
                            self._read_settings(io.BytesIO(value[22:]))
                        elif kind == b"ispe":
                            width = max(width, int.from_bytes(value[4:8]))
                            height = max(height, int.from_bytes(value[8:12]))
                self.sizes[item] = width, height
                self.work[item] += passes * (width + MARGIN) * (height + MARGIN)

    def _read_settings(self, settings: io.BytesIO) -> None:
        for _ in range(self._take(settings, 1)):
            # A byte of kind, which the decoder does not use, and the count.
            for _ in range(self._take(settings, 3) & 0xFFFF):
                unit = settings.read(self._take(settings, 2))
                if unit and not unit[0] & NOT_A_SLICE:
                    raise ValueError("picture among the settings")

    def _read_references(self, box: memoryview) -> None:
        wide = 4 if any(box[:1]) else 2
        for kind, reference in self._boxes(box[4:]):
            data = io.BytesIO(reference)
            item = self._take(data, wide)
            others = [self._take(data, wide) for _ in range(self._take(data, 2))]
            # The decoder goes by the count, not by the length of the box.
            if kind == b"uuid" or data.read(1):
                raise ValueError("reference of another length")
            if kind == b"dimg":
                self.parts[item] += others
            # Transparency is decoded with every image it belongs to.
            for other in others if kind == b"auxl" else ():
                self.parts[other].append(item)

    def _read_data(self, data: io.BytesIO, stored: dict[int, bytes]) -> None:
        version, sizes = self._take(data, 4) >> 24, self._take(data, 2)
        offset, length, base, index = (sizes >> shift & 15 for shift in (12, 8, 4, 0))
        index = index if version else 0
        if not {offset, length, base, index} <= {0, 4, 8}:
            raise ValueError("numbers of another size")
        wide, left = 4 if version == 2 else 2, len(stored[0])
        for _ in range(self._take(data, wide)):
            item, taken = self._take(data, wide), bytearray()
            source = stored.get(self._take(data, 2) & 15 if version else 0, b"")
            self._take(data, 2)
            start = self._take(data, base)
            for _ in range(self._take(data, 2)):
                self._take(data, index)
                first = (start + self._take(data, offset)) % 2**64
                taken += source[first : first + self._take(data, length)]
                if len(taken) > left:
                    raise ValueError("items take more bytes than the file holds")
            left -= len(taken)
            self.work[item] += len(taken) * self._byte_pixels
            if self.kinds.get(item) == b"hvc1":
                self._read_units(item, taken)

    def _read_units(self, item: int, data: bytearray) -> None:
        at = slices = pictures = 0
        while at + 6 < len(data) and self._numbers <= MAX_NUMBERS:
            self._numbers += 1
            if not data[at + 4] & NOT_A_SLICE:
                slices += 1
                pictures += data[at + 6] >> 7
            at += 4 + int.from_bytes(data[at : at + 4])
        if pictures > 1 or self._numbers > MAX_NUMBERS:
            raise ValueError("item with more pictures, or too many numbers")
        side = max(self.sizes[item]) + MARGIN
        self.work[item] += max(0, slices - 1) * SLICE_WIDTH * side


def declared_pixels(content: bytes, byte_pixels: int) -> tuple[int, int]:
    """The largest image, and the most work one image takes, both in pixels. A coded byte
    counts as ``byte_pixels``. Raises ValueError for a file that cannot be measured."""
    items = _Items(content, byte_pixels)
    images = [item for item, kind in items.kinds.items() if kind in IMAGES]
    areas = [width * height for width, height in (items.sizes[item] for item in images)]
    if not all(areas):
        raise ValueError("image item without a size")
    for item in TopologicalSorter(items.parts).static_order():
        items.work[item] += sum(items.work[part] for part in items.parts[item])
    return max(areas), max(items.work[item] for item in images)
