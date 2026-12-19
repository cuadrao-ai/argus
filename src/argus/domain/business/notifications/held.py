"""The bell's held-file run, ordered by when each file actually became held."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from argus.domain.ingestion.whatsapp.held import (
    HeldFile,
    InMemoryHeldFiles,
    PostgresHeldFiles,
)


@dataclass(frozen=True)
class HeldRun:
    newest: str
    newest_at: datetime
    started_at: datetime
    count: int


def waiting_run(files: Iterable[HeldFile]) -> HeldRun | None:
    rows = sorted(
        (row for row in files if row.held_at is not None),
        key=lambda row: (row.held_at, row.id),
    )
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
    waiting = [row for row in rows if row.state == "held"]
    newest = waiting[-1]
    return HeldRun(newest.id, newest.held_at, first.held_at, len(waiting))


def open_run(
    files: PostgresHeldFiles | InMemoryHeldFiles, user_id: str
) -> HeldRun | None:
    if isinstance(files, InMemoryHeldFiles):
        return waiting_run(files.list_for_user(user_id))
    row = files.waiting_run(user_id)
    return HeldRun(*row) if row else None
