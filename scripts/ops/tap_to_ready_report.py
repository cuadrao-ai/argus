"""Tap to ready, from production logs (#2633).

Reads ``render logs -o json`` on stdin: JSON objects one after another (or one
array of them), each with ``timestamp`` and ``message``. Prints p50, p95 and
max of each gap the ``document_ready`` lines carry, the new and duplicate
uploads the ``document_saved`` lines count, the reads that failed, the new
uploads still waiting for a read, and the batch time from the first
``document_saved`` to the last ``document_ready``. Gaps are in ms.

    render logs ... -o json | poetry run python -m scripts.ops.tap_to_ready_report
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime

from argus.domain.ingestion.documents.read_log import GAPS

TOTAL = "saved_to_ready"
_LINE = re.compile(r"\b(document_saved|document_ready)((?: \w+=\S*)+)")
_FIELD = re.compile(r"(\w+)=(\S*)")
_FRACTION = re.compile(r"(\.\d{6})\d+")
_SPACE = re.compile(r"\s*")


@dataclass(frozen=True)
class Line:
    event: str
    at: datetime
    fields: dict[str, object]


def _value(text: str) -> object:
    if text in {"None", "True", "False"}:
        return {"None": None, "True": True, "False": False}[text]
    try:
        return int(text)
    except ValueError:
        return text


def _timestamp(text: str) -> datetime:
    """Render's ISO time, with a ``Z`` and up to nanoseconds."""
    return datetime.fromisoformat(_FRACTION.sub(r"\1", text.replace("Z", "+00:00")))


def objects(text: str) -> Iterator[dict]:
    decoder, at = json.JSONDecoder(), _SPACE.match(text).end()
    while at < len(text):
        found, at = decoder.raw_decode(text, at)
        yield from found if isinstance(found, list) else [found]
        at = _SPACE.match(text, at).end()


def lines(logged: Iterable[dict]) -> list[Line]:
    found = []
    for entry in logged:
        match = _LINE.search(str(entry.get("message", "")))
        if match is not None:
            fields = {name: _value(value) for name, value in _FIELD.findall(match[2])}
            found.append(Line(match[1], _timestamp(entry["timestamp"]), fields))
    return sorted(found, key=lambda line: line.at)


def _rank(ordered: list[int], share: float) -> int:
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def report(logged: Iterable[dict]) -> str:
    found = lines(logged)
    saved = [line for line in found if line.event == "document_saved"]
    ready = [line for line in found if line.event == "document_ready"]
    duplicates = sum(line.fields.get("duplicate") is True for line in saved)
    failed = Counter(
        str(line.fields.get("code")) for line in ready if line.fields.get("outcome") == "failed"
    )
    ended = {line.fields.get("connection_id") for line in ready}
    waiting = {
        line.fields.get("connection_id")
        for line in saved
        if line.fields.get("duplicate") is False and line.fields.get("queued") is True
    } - ended
    batch = (
        f"{(ready[-1].at - saved[0].at).total_seconds():.1f} s"
        if saved and ready and ready[-1].at >= saved[0].at
        else "n/a"
    )
    out = [
        f"uploads {len(saved)}: new {len(saved) - duplicates}, duplicate {duplicates}",
        f"ready {len(ready)}: read {len(ready) - sum(failed.values())}, "
        f"failed {sum(failed.values())}"
        + "".join(f", {code} {count}" for code, count in sorted(failed.items())),
        f"waiting {len(waiting)}: new uploads with a queued read and no ready line",
        f"batch {batch}: first document_saved to last document_ready",
        "",
        f"{'gap_ms':<26}{'p50':>9}{'p95':>9}{'max':>9}{'n':>6}",
    ]
    for gap in (*GAPS, TOTAL):
        values = sorted(
            value for line in ready if isinstance(value := line.fields.get(gap), int)
        )
        if values:
            out.append(
                f"{gap:<26}{_rank(values, 0.5):>9}{_rank(values, 0.95):>9}"
                f"{values[-1]:>9}{len(values):>6}"
            )
        else:
            out.append(f"{gap:<26}{'-':>9}{'-':>9}{'-':>9}{0:>6}")
    return "\n".join(out) + "\n"


def main() -> None:
    sys.stdout.write(report(objects(sys.stdin.read())))


if __name__ == "__main__":
    main()
