"""Record origin and file intake history for the Bandeja and dossier."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from argus.domain.business.annotations import OWN_SOURCE_SQL
from argus.domain.business.contracts.authority import SentBy
from argus.domain.business.contracts.dossier import (
    AttachmentSource,
    BusinessDossier,
    ComparedDocument,
    ComparedFile,
    MessageSource,
    ReceiptPart,
    ReceiptPartDisplayField,
    RecordOrigin,
    WebActionSource,
)
from argus.domain.business.sent_by import receipt_senders
from argus.domain.request_reads import once

if TYPE_CHECKING:
    from argus.domain.business.bandeja_group import BandejaReason
    from argus.domain.business.transactions import ActionTransaction
    from argus.domain.ingestion.email_intake.store import EmailRelation

EmailFlag = tuple[tuple[str, ...], bool, datetime | None]


class OriginUpload(BaseModel):
    """The original upload metadata retained by the document store."""

    model_config = ConfigDict(from_attributes=True)
    connection_id: str
    filename: str | None
    size_bytes: int | None
    created_at: datetime


def email_flags(relations: Mapping[str, EmailRelation]) -> dict[str, EmailFlag]:
    return {
        key: (tuple(row["delivery_ids"]), row["grouped"], row["first_received_at"])
        for key, row in relations.items()
    }


@dataclass(frozen=True)
class UploadIntake:
    captured: frozenset[str]
    emails: Mapping[str, EmailFlag]
    whatsapp_arrivals: Mapping[str, datetime] = field(default_factory=dict)

    @classmethod
    def stored(cls, tx: ActionTransaction) -> UploadIntake:
        """The Business's arrivals, read once in a request that only reads."""

        owner = tx.context.owner_id
        space = str(tx.context.actor.space_id)
        return once(("upload_intake", space, owner), lambda: cls._read(tx, space, owner))

    @classmethod
    def _read(cls, tx: ActionTransaction, space: str, owner: str) -> UploadIntake:
        from argus.domain.ingestion.email_intake.store import PostgresEmailStore
        from argus.domain.ingestion.whatsapp.store import BUSINESS_CAPTURE
        from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
        from argus.domain.postgres_connection import BorrowedConnection

        pool = BorrowedConnection(tx.connection)
        captured = PostgresWhatsAppStore(pool).captured_connections(destination_owner_id=owner)
        arrivals = tx.rows(
            "select wa.connection_id::text as id,min(wa.received_at) as received_at"
            " from public.whatsapp_inbound_messages wa join public.financial_source_connections c"
            " on c.id=wa.connection_id where c.owner_space_id=%s and c.user_id=%s"
            f" and {BUSINESS_CAPTURE} group by wa.connection_id", (space, owner),
        )
        # A record can carry a WhatsApp attachment without an inbound webhook row.
        sources = tx.rows(
            "select distinct s.connection_id::text as id from public.business_sources s"
            " join public.financial_source_connections c on c.id=s.connection_id"
            " and c.owner_space_id=s.space_id"
            " where s.space_id=%s and c.user_id=%s and s.kind='attachment' and s.channel='whatsapp'",
            (space, owner),
        )
        return cls(
            captured.union(row["id"] for row in sources),
            email_flags(PostgresEmailStore(pool).membership(space)),
            {row["id"]: row["received_at"] for row in arrivals},
        )

    def arrival(self, connection_id: str, saved_at: datetime) -> datetime:
        """The earliest file or inbound message, even when processing ran later."""
        email = self.emails.get(connection_id)
        candidates = (saved_at, self.whatsapp_arrivals.get(connection_id), email[2] if email else None)
        return min(at for at in candidates if at is not None)

    def deliveries(self, connection_id: str) -> tuple[str, ...]:
        flag = self.emails.get(connection_id)
        return flag[0] if flag else ()


@dataclass(frozen=True)
class DraftArrival:
    received_at: datetime
    first_source_id: UUID
    file_source_id: UUID | None
    filename: str | None


def first_draft_sources(
    tx: ActionTransaction, draft_ids: Sequence[UUID], intake: UploadIntake | None = None
) -> dict[UUID, tuple[dict, dict | None]]:
    """Each record's first own source and first own file in actual arrival order."""
    if not draft_ids:
        return {}
    rows = tx.rows(
        "select l.draft_id,s.id,s.connection_id,d.draft->>'filename' as filename,"
        " coalesce((d.draft->>'created_at')::timestamptz,s.received_at) as received_at"
        " from public.business_draft_sources l join public.business_sources s"
        " on s.id=l.source_id and s.space_id=l.space_id"
        " left join public.financial_document_extractions d on d.connection_id=s.connection_id"
        f" where l.space_id=%s and l.draft_id=any(%s::uuid[]) and {OWN_SOURCE_SQL} order by s.id",
        (tx.context.actor.space_id, list(draft_ids)),
    )
    grouped: dict[UUID, list[dict]] = {}
    for row in rows:
        if row.get("connection_id") is not None:
            if intake is None:
                intake = UploadIntake.stored(tx)
            row["received_at"] = intake.arrival(str(row["connection_id"]), row["received_at"])
        grouped.setdefault(row["draft_id"], []).append(row)
    found = {}
    for draft_id, sources in grouped.items():
        sources.sort(key=lambda row: row["received_at"])
        first = sources[0]
        file = next((row for row in sources if row.get("connection_id")), None)
        found[draft_id] = (first, file)
    return found


def draft_arrivals(
    tx: ActionTransaction, draft_ids: Sequence[UUID], intake: UploadIntake | None = None
) -> dict[UUID, DraftArrival]:
    return {
        draft_id: DraftArrival(
            first["received_at"], first["id"], file["id"] if file else None,
            file["filename"] if file else None,
        )
        for draft_id, (first, file) in first_draft_sources(tx, draft_ids, intake).items()
    }


def record_origins(
    tx: ActionTransaction | None,
    sources: Sequence[OriginUpload | MessageSource | WebActionSource],
    intake: UploadIntake,
    message_senders: Mapping[str, SentBy] | None = None,
) -> dict[str, RecordOrigin]:
    """Resolve intake and viewer-scoped senders together for one record or a page."""
    uploads = []
    for doc in sources:
        if isinstance(doc, OriginUpload):
            at = intake.arrival(doc.connection_id, doc.created_at)
            email = intake.emails.get(doc.connection_id)
            channel = "whatsapp" if doc.connection_id in intake.captured else "web"
            if email and email[2] == at:
                channel = "email"
            uploads.append({
                "id": doc.connection_id, "channel": channel, "received_at": at,
                "email_delivery_ids": intake.deliveries(doc.connection_id),
            })
    senders = receipt_senders(tx, uploads) if tx and uploads else {}
    by_id = {view["id"]: view for view in uploads}
    result = {}
    for source in sources:
        if isinstance(source, OriginUpload):
            key = source.connection_id
            channel, at = by_id[key]["channel"], by_id[key]["received_at"]
            sender = senders.get(key)
            filename, size = source.filename or None, source.size_bytes
        else:
            key, at = str(source.id), source.received_at
            channel = "note" if source.channel == "web" else source.channel
            sender = (message_senders or {}).get(key)
            filename = size = None
        result[key] = RecordOrigin(
            channel=channel,
            sent_by=sender,
            received_at=at,
            filename=filename,
            size_bytes=size,
        )
    return result


def with_source_channels(
    dossier: BusinessDossier, intake: UploadIntake
) -> BusinessDossier:
    """Each evidence or compared file carries its own upload channel."""

    def file_origin(file: AttachmentSource | ComparedFile) -> dict:
        key = str(file.connection_id)
        upload = OriginUpload(
            connection_id=key, created_at=file.received_at, filename=file.filename, size_bytes=None
        )
        return record_origins(None, [upload], intake)[key].model_dump(include={"channel", "received_at"})

    def compared(document: ComparedDocument) -> ComparedDocument:
        file = document.file
        if file is None:
            return document
        return document.model_copy(
            update={"file": file.model_copy(update=file_origin(file))}
        )

    sources = tuple(
        source.model_copy(
            update={
                **file_origin(source),
                "email_delivery_ids": intake.deliveries(str(source.connection_id)),
            }
        )
        if isinstance(source, AttachmentSource)
        else source
        for source in dossier.sources
    )
    candidates = []
    for candidate in dossier.duplicate_candidates:
        pair = candidate.comparison
        comparison = pair.model_copy(
            update={"document": compared(pair.document), "other": compared(pair.other)}
        )
        candidates.append(candidate.model_copy(update={"comparison": comparison}))
    return dossier.model_copy(
        update={"sources": sources, "duplicate_candidates": tuple(candidates)}
    )


def _sender_display_value(value: object) -> object:
    if value is None:
        return None
    sender = SentBy.model_validate(value)
    if sender.kind == "email":
        return sender.address
    if sender.kind == "whatsapp":
        return ("phone", sender.phone_last4)
    person = sender.person
    if person is None:
        return None
    return person.display_name or person.email or ("person", person.shown_as)


def part_display_fields(
    ordered: Sequence[Mapping[str, object]],
    fields: tuple[ReceiptPartDisplayField, ...],
) -> tuple[tuple[ReceiptPartDisplayField, ...], ...]:
    """Only the first part with a given displayed value contributes it to a row."""
    seen: dict[ReceiptPartDisplayField, set[object]] = {field: set() for field in fields}
    result = []
    for part in ordered:
        visible = []
        for name in fields:
            value = part[name]
            key = _sender_display_value(value) if name == "sent_by" else value
            if key not in seen[name]:
                seen[name].add(key)
                visible.append(name)
        result.append(tuple(visible))
    return tuple(result)


def dossier_parts(
    rows: Sequence[dict],
    origins: Mapping[str, RecordOrigin],
    *,
    reading: Collection[UUID],
    may_read_again: Callable[[], bool],
):
    """A record's original files (``rows``) in the order they arrived, each as
    its own sender shows. Two joined files have one read, of both, and the
    second file's draft holds how it ended: that file says so until the read
    lands on the record. ``reading``: the files a read is running or waiting
    for. ``may_read_again``: whether this person may ask for the read again,
    asked only for a read that can be asked again."""
    from argus.domain.business.actions.mutations import read_refusal
    from argus.domain.business.bandeja_group import READ_HELD
    from argus.domain.business.receipts import failure_attention
    from argus.domain.ingestion.documents.failures import repeats
    from argus.domain.ingestion.documents.models import ExtractionBatch

    if len(rows) > 1 and not any(r["receipt_part"] for r in rows):
        # An old multi-source draft isn't a manually joined receipt.
        return ()
    parts = []
    for row in rows:
        draft, pair = row["draft"], row["pair_read"]
        origin = origins[str(row["connection_id"])]
        state, again = "read", False
        if pair is not None and not pair.get("landed"):
            code = draft.get("error_code")
            held = failure_attention(code or "")
            if row["connection_id"] in reading:
                state = "reading"
            elif held in READ_HELD:
                state = "held_day" if held == "read_budget_day" else "held_month"
            elif draft["status"] == "needs_attention":
                state = "cant_read"
            else:
                state = "not_read"
            saved = pair.get("batch")
            # ``Receipt.preparable``'s rule, for the read of both files.
            again = (
                state in ("cant_read", "not_read")
                and bool(draft.get("source_available"))
                and not repeats(code)
                and (
                    saved is None
                    or read_refusal(ExtractionBatch.model_validate(saved)) is None
                )
                and may_read_again()
            )
        parts.append(dict(
            receipt_id=row["connection_id"], filename=draft["filename"], media_type=draft["media_type"],
            size_bytes=draft["size_bytes"],
            channel=origin.channel, sent_by=origin.sent_by, received_at=origin.received_at,
            read_state=state, retry_available=again,
        ))
    ordered = sorted(parts, key=lambda p: (p["received_at"], p["receipt_id"]))
    displayed = part_display_fields(ordered, ("channel", "sent_by", "filename", "size_bytes"))
    return tuple(
        ReceiptPart(**part, display_fields=fields)
        for part, fields in zip(ordered, displayed, strict=True)
    )


def part_read_gap(parts: Sequence[ReceiptPart]) -> BandejaReason | None:
    """What keeps a joined record from any accept while the one read of both
    files is not its reading: a read running or held by the read limit, or
    one that ended and holds the record until it is read again."""

    waiting = next((part.read_state for part in parts if part.read_state != "read"), None)
    if waiting is None:
        return None
    return "reading" if waiting in ("reading", "held_day", "held_month") else "blocked"
