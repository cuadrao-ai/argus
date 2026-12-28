"""What the activity feed shows of a ledger row. The server projects each row
to these shapes; the raw command, the input hash and every id but the
object's stay in the ledger."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BeforeValidator,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from argus.domain.business.contracts.actions import DuplicateDecision
from argus.domain.business.contracts.authority import (
    ActorKind,
    PersonShown,
    require_shown,
)
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.roles import BusinessRole
from argus.domain.profile_images.appearance import AvatarTheme

ActivityAction = Literal[
    "review_draft",
    "approve_expense",
    "approve_income",
    "approve_refund",
    "reopen_draft",
    "delete_document",
    "restore_document",
    "purge_document",
    "capture_note",
    "create_receipt_documents",
    "prepare_attachment",
    "add_part",
    "join_parts",
    "separate_parts",
    "rebind_attachment",
    "settle_remainder",
    "mark_personal",
    "decide_606",
    "resolve_duplicate",
    "edit_current_note",
    "append_supporting_file",
    "unlink_supporting_file",
    "restore_supporting_file",
    "receipt_upload",
    "receipt_review",
    "receipt_confirm",
    "set_business_rnc",
    "set_business_legal_name",
    "business_propose_activity",
    "business_attach_source",
    "business_propose_allocation",
    "business_ask",
    "owner_grant",
    "grant_access",
    "invite_access",
    "accept_invite",
    "revoke_grant",
    "revoke_invite",
    "change_role",
    "ownership_transferred",
    "receipt_reading_enabled",
    "receipt_reading_disabled",
    "expire_document",
    "invoice_setup_saved",
    "invoice_certificate_saved",
    "invoice_range_added",
    "invoice_sent",
    "invoice_accepted",
    "other",
]
ObjectKind = Literal["draft", "receipt", "grant", "invite"]
Area = Literal["documents", "records", "invoicing", "business"]
ActionGroup = Literal[
    "uploads",
    "reading",
    "reviews",
    "approvals",
    "edits",
    "files",
    "invoices",
    "access",
    "settings",
]
Membership = Literal["current", "former"]
#: How an uploaded receipt came in when not through the web.
UploadChannel = Literal["whatsapp"]
#: An opaque id per person and Business; never an account id or an email.
ActorId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


def _query_integer(value: object) -> object:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return value


PageSize = Annotated[Literal[25, 50, 100], BeforeValidator(_query_integer)]


def _require_named(actor: ActivityActor | ActivityFacetActor) -> None:
    """A person reads as ``PersonName`` does; automated work names no one,
    and the screen words it from ``kind``."""

    if (actor.shown_as is None) != (actor.kind == "extractor"):
        raise ValueError("only automated work names no one")
    require_shown(actor.display_name, actor.email, actor.shown_as)


class ActivityActor(Contract):
    display_name: str | None
    email: str | None = None
    shown_as: PersonShown | None = None
    kind: ActorKind
    id: ActorId | None = None
    membership: Membership | None = None

    avatar_theme: AvatarTheme | None = None
    photo_url: str | None = None
    photo_version: str | None = None

    @model_validator(mode="after")
    def named(self) -> ActivityActor:
        _require_named(self)
        return self


class ActivityObject(Contract):
    kind: ObjectKind
    id: UUID
    label: str | None = None
    #: The document is purged: it has no label, and nothing opens it.
    purged: bool = False


class ActivityItem(Contract):
    id: str
    occurred_at: datetime
    #: ``None`` when the source recorded no actor: "Actor no registrado".
    actor: ActivityActor | None
    action: ActivityAction
    object: ActivityObject | None = None
    area: Area | None = None
    group: ActionGroup | None = None
    #: Listed only for a reader who may manage.
    restricted: bool = False
    role: BusinessRole | None = None
    personal: bool | None = None
    include: bool | None = None
    #: How a possible repeat was settled; ``same_purchase`` deleted the document.
    decision: DuplicateDecision | None = None
    #: ``None`` on a web upload and on every other action.
    channel: UploadChannel | None = None
    count: int | None = Field(default=None, ge=1, exclude_if=lambda value: value is None)


class ActivityFacetActor(Contract):
    id: ActorId
    display_name: str | None
    email: str | None = None
    shown_as: PersonShown | None = None
    kind: ActorKind
    membership: Membership | None = None

    @model_validator(mode="after")
    def named(self) -> ActivityFacetActor:
        _require_named(self)
        return self


class ActivityPage(Contract):
    items: tuple[ActivityItem, ...]
    next_cursor: str | None = None
    #: Every actor with a row the reader may see; the first page only.
    actors: tuple[ActivityFacetActor, ...] | None = None
    areas: tuple[Area, ...]
    action_groups: tuple[ActionGroup, ...]


class ActivityFilters(Contract):
    """The filter set one page was read with. Dates are calendar days in the
    Business time zone, inclusive. Within one field the values are OR'ed;
    across fields they are AND'ed. A cursor is bound to the whole set."""

    since: date | None = None
    until: date | None = None
    actors: tuple[ActorId, ...] = ()
    areas: tuple[Area, ...] = ()
    groups: tuple[ActionGroup, ...] = ()
    #: Words the actor's name or the object's label must hold; blank is none.
    q: str | None = None

    @field_validator("q", mode="after")
    @classmethod
    def trimmed(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("actors", "areas", "groups", mode="after")
    @classmethod
    def canonical(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(values)))

    @model_validator(mode="after")
    def ordered_days(self) -> ActivityFilters:
        if self.since is not None and self.until is not None and self.since > self.until:
            raise ValueError("the range ends before it starts")
        if self.until is not None and self.until >= date.max:
            raise ValueError("the calendar holds no day after the range's end")
        return self
