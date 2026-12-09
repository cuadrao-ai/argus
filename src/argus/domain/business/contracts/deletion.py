from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from psycopg.types.range import TimestamptzRange
from pydantic import Field, computed_field, model_validator

from argus.domain.business.bandeja_group import ApprovalGroup
from argus.domain.business.contracts.authority import PersonShown
from argus.domain.business.contracts.facts import Contract

#: How long a deleted document stays in Eliminados before it is purged, and
#: how long an unlinked supporting file can be restored before its bytes are
#: erased. The privacy text promises deletion within 10 business days.
PURGE_AFTER = timedelta(days=7)


DeletionReason = Literal["duplicate"]


class DeletingActor(Contract):
    """Who deleted the document, named live for the viewer as ``PersonName``
    reads. The stored marker keeps only the id (``people.named_deletion``)."""

    actor_id: UUID
    display_name: str | None = None
    email: str | None = None
    shown_as: PersonShown | None = None


class PreviousDocumentState(Contract):
    state: str
    group: ApprovalGroup | None
    events: dict[str, Literal["open", "dismissed"]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )


class PurgeWindow(Contract):
    """One deadline for a deletion or unlink. SQL readers use the very same
    closed interval as expired(), before counting or paging."""
    at: datetime

    @staticmethod
    def expired_times(now: datetime | None = None) -> TimestamptzRange:
        return TimestamptzRange(None, (now or datetime.now(timezone.utc)) - PURGE_AFTER, "(]")

    @computed_field
    @property
    def purge_at(self) -> datetime:
        return self.at + PURGE_AFTER

    def expired(self, now: datetime | None = None) -> bool:
        return self.at in self.expired_times(now)

    def require_available(self) -> None:
        if self.expired():
            from argus.domain.business.authority import ActionError

            raise ActionError("not_found", "business_document_purged")


class DeletedDocument(PurgeWindow):
    actor: DeletingActor
    key: str
    previous_state: PreviousDocumentState
    #: Why it was deleted, when the person gave a reason by how they deleted
    #: it. Absent for a plain delete.
    reason: DeletionReason | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="before")
    @classmethod
    def _derived(cls, value: object) -> object:
        # A wire copy carries purge_at; the stored marker never does.
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key != "purge_at"}
        return value

    def can_restore(self, now: datetime | None = None) -> bool:
        return not self.expired(now)

    def stored(self) -> dict:
        return self.model_dump(
            mode="json",
            exclude={"purge_at": True, "actor": {"display_name", "email", "shown_as"}},
        )


class DocumentCommand(Contract):
    action: Literal["delete_document", "restore_document", "purge_document"]
    document_id: UUID


class DocumentActionResult(Contract):
    document_id: UUID
    deleted: bool


def deletion(state: str, resolution: dict) -> DeletedDocument | None:
    marker = resolution.get("deleted")
    return (
        DeletedDocument.model_validate(marker)
        if state == "dismissed" and marker
        else None
    )
