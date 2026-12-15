"""A person's notices: one per live invitation addressed to them, and one for
their WhatsApp files waiting for a Business.

The access store says which invitations are alive (its one liveness rule) and
the held files say what waits. This module adds only what the bell owns:
whether the person has read each.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from argus.domain.business.access import INVITE_LIFETIME
from argus.domain.business.memberships import RecipientInvitation
from argus.domain.business.notifications.held import HeldRun
from argus.domain.business.notifications.store import Kind
from argus.domain.business.roles import BusinessRole

INVITATION: Kind = "invitation_received"


class ReadMarks(Protocol):
    def read_subjects(
        self, recipient_user_id: str, kind: Kind, subject_ids: Collection[str]
    ) -> set[str]: ...

    def mark_read(
        self, recipient_user_id: str, kind: Kind, subjects: Iterable[tuple[str, str]]
    ) -> None: ...

    def held_file_read(self, recipient_user_id: str) -> tuple[datetime, str] | None: ...

    def read_held_file(
        self, recipient_user_id: str, file_id: str, held_at: datetime
    ) -> None: ...


class InvitationNotice(BaseModel):
    """``id`` is the invitation's id: the same one the email link carries."""

    id: str
    kind: Literal["invitation_received"] = "invitation_received"
    business_id: str
    business_name: str | None
    requested_role: BusinessRole
    unread: bool


class HeldFilesNotice(BaseModel):
    """``id`` names the newest waiting file."""

    id: str
    kind: Literal["whatsapp_files_waiting"] = "whatsapp_files_waiting"
    count: int
    unread: bool


def notices(
    marks: ReadMarks,
    person_id: str,
    invitations: Sequence[RecipientInvitation],
    run: HeldRun | None,
) -> list[InvitationNotice | HeldFilesNotice]:
    """Newest first. Invitations share one lifetime, so one was sent a lifetime
    before it expires; the waiting run arrived with its first file."""

    read = marks.read_subjects(person_id, INVITATION, [i["id"] for i in invitations])
    dated: list[tuple[tuple[datetime, str], InvitationNotice | HeldFilesNotice]] = [
        (
            (i["expires_at"] - INVITE_LIFETIME, i["id"]),
            InvitationNotice(
                id=i["id"],
                business_id=i["space_id"],
                business_name=i["name"] or None,
                requested_role=i["requested_role"],
                unread=i["id"] not in read,
            ),
        )
        for i in invitations
    ]
    if run is not None:
        place = marks.held_file_read(person_id)
        unread = place is None or place < (run.newest_at, run.newest)
        notice = HeldFilesNotice(id=run.newest, count=run.count, unread=unread)
        dated.append(((run.started_at, run.newest), notice))
    return [notice for _, notice in sorted(dated, key=lambda d: d[0], reverse=True)]


def mark_read(
    marks: ReadMarks,
    person_id: str,
    invitations: Sequence[RecipientInvitation],
    ids: Collection[str],
    run: HeldRun | None,
) -> int:
    """Marks the named live notices read and says how many were unread.
    ``notices`` alone says which are unread."""

    listed = notices(marks, person_id, invitations, run)
    named = [n for n in listed if n.unread and n.id in ids]
    marks.mark_read(
        person_id,
        INVITATION,
        [(n.business_id, n.id) for n in named if isinstance(n, InvitationNotice)],
    )
    if run is not None and any(isinstance(n, HeldFilesNotice) for n in named):
        marks.read_held_file(person_id, run.newest, run.newest_at)
    return len(named)
