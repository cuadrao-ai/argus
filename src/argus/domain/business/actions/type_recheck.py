"""The open drafts a Business's first tax id types again.

A draft read while the Business had no number is a receipt the read chose:
nothing told a sale from a purchase, nor the Business from the seller on a
comprobante it issued. The first number is that missing fact, so the read's
rules run once more over the drafts still open.
"""

from __future__ import annotations

from loguru import logger

from argus.domain.business.actions import dossier, mutations
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import (
    BusinessResolution,
    Known,
    fiscal_number_field,
)
from argus.domain.business.document_type import (
    PRINTED_PARTIES,
    Party,
    buyer_tax_id,
    issuer_tax_id,
    resolved_document_type,
    saved_parties,
)
from argus.domain.business.fiscal_identity import (
    misread_of,
    normalized_taxpayer_id,
    self_billed,
)
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.models import ExtractionBatch
from argus.domain.ingestion.reconcile.store_postgres import listed_event

#: What the recheck reads of a Business draft, beside its fiscal facts.
_READ = {"document_type": "text", "document_type_detected": "boolean", "dgii_qr": "jsonb"}
_OPEN_DRAFTS = (
    "select e.id::text as id,e.version,"
    f"case when jsonb_typeof(r.{PRINTED_PARTIES})='object' then "
    "jsonb_build_object('issuer',"
    f"(r.{PRINTED_PARTIES}->'issuer')-'name','buyer',"
    f"(r.{PRINTED_PARTIES}->'buyer')-'name') end as {PRINTED_PARTIES},"
    + "".join(f"b.{name}," for name in _READ)
    + "case when f.rnc is not null then jsonb_build_object('rnc',f.rnc) end as fiscal,"
    "f.ncf->>'value' as ncf,f.ecf->>'value' as ecf"
    " from public.financial_import_events e"
    # The resolution is large and often toasted. Split each object once
    # rather than decompressing the whole resolution for each field.
    f" cross join lateral jsonb_to_record(e.resolution) as r({PRINTED_PARTIES} jsonb,business jsonb)"
    " cross join lateral jsonb_to_record(r.business) as b("
    + ",".join(f"{name} {column_type}" for name, column_type in _READ.items())
    + ",facts jsonb)"
    " cross join lateral jsonb_to_record("
    "case when jsonb_typeof(b.facts->'fiscal')='object' then b.facts->'fiscal' end"
    ") as f(rnc jsonb,ncf jsonb,ecf jsonb)"
    " where e.user_id=%s and e.owner_space_id=%s and e.state='open'"
    f" and e.resolution ? 'business' and {listed_event('e')}"
    " order by e.created_at,id"
)


def recheck_open_drafts(tx: ActionTransaction) -> int:
    """Makes a Venta of each open receipt the read chose whose issuer is the
    Business's own number, still marked as the read's choice. The issuer is
    the one the read printed, whatever RNC a person has set since. A type a
    person named and an approved record stay. A purchase the Business issued
    stays a receipt, and names its seller again when the read had put the
    Business there. A draft the change refuses stays as it was, so it never
    blocks saving the number. Each revision stores why it exists; the answer
    is how many drafts became a Venta."""

    own = mutations.business_tax_id(tx)
    own_digits = normalized_taxpayer_id(own)
    moved = 0
    actor = tx.authorization.provenance.model_copy(update={"actor_kind": "extractor"})
    for draft in tx.rows(_OPEN_DRAFTS, (tx.context.owner_id, tx.context.actor.space_id)):
        resolution = BusinessResolution.model_validate(
            {
                **{name: draft[name] for name in _READ if draft[name] is not None},
                "facts": {"fiscal": draft["fiscal"]},
            }
        )
        if resolution.document_type == "venta":
            continue
        fiscal = resolution.facts.fiscal
        rnc = fiscal.rnc if fiscal is not None and isinstance(fiscal.rnc, Known) else None
        read_rnc = rnc.value if rnc is not None else None
        number_field = fiscal_number_field(ncf=draft["ncf"], ecf=draft["ecf"])
        number = draft[number_field] if number_field is not None else None
        document_type = resolution.document_type
        if resolution.document_type_detected:
            issuer, buyer = (
                saved_parties(draft)
                or _newest_printed(tx, draft["id"])
                or (Party(tax_id=read_rnc), Party())
            )
            document_type, _ = resolved_document_type(
                None,
                issuer_tax_id(resolution.dgii_qr, issuer.tax_id),
                own,
                buyer_tax_id=buyer_tax_id(resolution.dgii_qr, buyer.tax_id),
                number=number,
            )
        sale = document_type == "venta"
        names_us = (
            self_billed(number)
            and own_digits is not None
            and rnc is not None
            and rnc.origin in mutations.READ_ORIGINS
            and misread_of(rnc.value, own_digits)
        )
        if not sale and not names_us:
            continue
        source_ids = tuple(
            row["source_id"]
            for row in tx.rows(
                "select source_id from public.business_draft_sources"
                " where space_id=%s and draft_id=%s order by source_id",
                (tx.context.actor.space_id, draft["id"]),
            )
        )
        try:
            with tx.connection.transaction():
                written = mutations.revise(
                    tx,
                    ExistingDraft(draft_id=draft["id"], version=draft["version"]),
                    None,
                    source_ids,
                    actor,
                    document_type="venta" if sale else None,
                    document_type_detected=sale,
                    reason="business_rnc_set",
                )
        except ActionError as error:
            logger.warning(
                "business_document_type_recheck_refused draft_id={} code={}",
                draft["id"],
                error.code,
            )
            continue
        if written.version == draft["version"]:
            continue
        moved += sale
        logger.info(
            "business_document_type_rechecked draft_id={} type={}",
            draft["id"],
            document_type,
        )
    return moved


def _newest_printed(tx: ActionTransaction, draft_id: str) -> tuple[Party, Party] | None:
    """The parties of a draft read before they were kept, from its stored read."""

    stored = dossier.newest_read(tx, draft_id, with_receipt=False)
    return stored and mutations.printed_parties(ExtractionBatch.model_validate(stored[1]))
