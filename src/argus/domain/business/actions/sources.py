from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.dossier import AttachmentSource, SourceEvidence
from argus.domain.business.transactions import ActionTransaction


def require_sources(tx: ActionTransaction, source_ids: tuple[UUID, ...]) -> None:
    found = tx.rows(
        "select id from public.business_sources where space_id=%s and id=any(%s::uuid[])",
        (tx.context.actor.space_id, list(source_ids)),
    )
    if {row["id"] for row in found} != set(source_ids):
        raise ActionError("not_found", "business_record_not_found")


def record_source(tx: ActionTransaction, key: str, evidence: SourceEvidence) -> UUID:
    if not 1 <= len(key) <= 200:
        raise ActionError("invalid_input", "source_key_invalid")
    attachment = isinstance(evidence, AttachmentSource)
    connection_id = evidence.connection_id if attachment else None
    text = None if attachment else evidence.text
    if attachment and not tx.rows(
        "select id from public.financial_source_connections"
        " where id=%s and owner_space_id=%s and user_id=%s and status<>'disconnected'",
        (connection_id, tx.context.actor.space_id, tx.context.owner_id),
    ):
        raise ActionError("not_found", "business_record_not_found")
    existing = tx.rows(
        "select id,kind,channel,text_content,connection_id,received_at"
        " from public.business_sources where space_id=%s and source_key=%s",
        (tx.context.actor.space_id, key),
    )
    if existing:
        row = existing[0]
        if (row["kind"], row["channel"], row["text_content"], row["connection_id"]) != (
            evidence.kind,
            evidence.channel,
            text,
            connection_id,
        ):
            raise ActionError("idempotency_conflict", "source_identity_conflict")
        return row["id"]
    tx.rows(
        "insert into public.business_sources"
        " (id,space_id,kind,channel,source_key,text_content,connection_id,received_at)"
        " values (%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            evidence.id,
            tx.context.actor.space_id,
            evidence.kind,
            evidence.channel,
            key,
            text,
            connection_id,
            evidence.received_at,
        ),
    )
    return evidence.id


@dataclass(frozen=True)
class AttachmentProof:
    transaction: ActionTransaction
    source_ids: tuple[UUID, ...]
    legacy_drafts: frozenset[str]


def prove_attachment(tx: ActionTransaction, source_ids: tuple[UUID, ...]) -> AttachmentProof:
    require_sources(tx, source_ids)
    found = tx.rows(
        "select distinct e.id::text as draft_id from public.business_sources s"
        " join public.financial_import_observations o on o.connection_id=s.connection_id"
        " join public.financial_import_events e on e.id=o.event_id and e.owner_space_id=s.space_id"
        " where s.id=any(%s::uuid[]) and s.space_id=%s and e.user_id=%s"
        " and not (e.resolution ? 'business')",
        (list(source_ids), tx.context.actor.space_id, tx.context.owner_id),
    ) if source_ids else []
    return AttachmentProof(tx, source_ids, frozenset(row["draft_id"] for row in found))


def attach(
    tx: ActionTransaction, draft_id: str, sources: tuple[UUID, ...],
    proof: AttachmentProof | None = None,
) -> None:
    checked = proof if proof is not None else prove_attachment(tx, sources)
    if checked.transaction is not tx or checked.source_ids != sources:
        raise ActionError("not_found", "business_record_not_found")
    if checked.legacy_drafts - {draft_id}:
        raise ActionError("invalid_input", "business_legacy_conversion_unsupported")
    for source_id in sources:
        tx.rows(
            "insert into public.business_draft_sources(space_id,draft_id,source_id)"
            " values (%s,%s,%s) on conflict (draft_id,source_id) do nothing",
            (tx.context.actor.space_id, draft_id, source_id),
        )
