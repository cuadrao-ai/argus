"""The bell's notice for WhatsApp files waiting in Archivos sin negocio.

The held files own the count: their rows in state ``held``. The notice lasts
one waiting run, from a file held while nothing waited until nothing waits.
The run is named by its first file, so a reading holds while the run only
grows or shrinks, and a run that starts later is unread again.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from argus.domain.ingestion.whatsapp.held import HeldFile


@dataclass(frozen=True)
class HeldRun:
    id: str
    started_at: datetime
    count: int


def waiting_run(files: Iterable[HeldFile]) -> HeldRun | None:
    rows = sorted(files, key=lambda row: (row.held_at, row.id))
    first: HeldFile | None = None
    # When the run's last file stopped waiting; None while one still waits.
    until: datetime | None = None
    for row in rows:
        if first is None or (until is not None and row.held_at > until):
            first, until = row, row.settled_at
        elif until is not None:
            until = None if row.settled_at is None else max(until, row.settled_at)
    if first is None or until is not None:
        return None
    return HeldRun(first.id, first.held_at, sum(row.state == "held" for row in rows))
