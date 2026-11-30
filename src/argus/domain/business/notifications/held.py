"""What waits for a person in Archivos sin negocio.

``waiting_count`` is the one count of a person's waiting files: the bell's
notice and the Ajustes WhatsApp section both show it. The bell's notice lasts
one waiting run, from a file held while nothing waited until nothing waits.
The notice is named by its newest waiting file, and a reading keeps that
name. So the notice is unread again when a file arrives after the reading, and
it stays read while files only leave. Files are ordered by ``held_at``, then
``id``; a reading only moves forward in that order.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from argus.domain.ingestion.whatsapp.held import HeldFile


@dataclass(frozen=True)
class HeldRun:
    newest: str
    newest_at: datetime
    started_at: datetime
    count: int
    # The newest waiting file and each file that arrived after it and left.
    # A reading that names one of them has seen every waiting file.
    caught_up: frozenset[str]


def waiting_count(files: Iterable[HeldFile]) -> int:
    """The person's held rows still in state ``held``."""

    return sum(row.state == "held" for row in files)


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
    newest = max(at for at, row in enumerate(rows) if row.settled_at is None)
    return HeldRun(
        rows[newest].id,
        rows[newest].held_at,
        first.held_at,
        waiting_count(rows),
        frozenset(row.id for row in rows[newest:]),
    )
