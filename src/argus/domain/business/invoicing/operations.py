"""The operation of an invoice that the first trial sent, from its evidence."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from psycopg import Cursor

from argus.domain.business.contracts.invoicing import (
    FiscalOperation,
    FiscalState,
    Observation,
)

_RANK = [
    "unreported",
    "REGISTERED",
    "TO_SEND",
    "WAITING_RESPONSE",
    "TO_NOTIFY",
    "FINISHED",
]


def project(
    observations: Sequence[Observation],
    *,
    contacted: bool,
    identified: bool,
    attempts: int = 0,
) -> FiscalState:
    processing, legal, xml, pdf = "unreported", "unreported", "unreported", "unreported"
    review = False
    unknown = False
    codes: list[str] = []
    for event in observations:
        if _RANK.index(event.processing) > _RANK.index(processing):
            processing = event.processing
        if event.legal != "unreported":
            if legal == "unreported":
                legal = event.legal
            elif legal != event.legal:
                review = True
        if event.xml != "unreported":
            xml = event.xml
        if event.pdf != "unreported":
            pdf = event.pdf
        if event.code and event.code not in codes:
            codes.append(event.code)
        review |= event.source == "conflict"
        unknown |= event.source == "unknown"
    submission = (
        "identified"
        if identified
        else (
            "unknown" if unknown or review else ("contacted" if contacted else "prepared")
        )
    )
    reconciliation = "not_needed"
    if contacted and (
        not identified or processing != "FINISHED" or legal == "unreported"
    ):
        reconciliation = "identity_missing" if not identified else "pending"
        if attempts >= 20:
            reconciliation = "exhausted"
    if review:
        reconciliation = "conflict"
    return FiscalState(
        submission=submission,
        processing=processing,
        legal=legal,
        xml=xml,
        pdf=pdf,
        reconciliation=reconciliation,
        diagnostics=tuple(codes[-16:]),
        needs_review=review
        or (contacted and not identified)
        or reconciliation == "exhausted",
    )


def operation_view(row: dict[str, Any], evidence: Iterable[dict]) -> FiscalOperation:
    return FiscalOperation(
        id=row["id"],
        invoice_id=row["case_data"].get("invoice_id"),
        invoice_revision_id=row["case_data"].get("invoice_revision_id"),
        business_id=row["space_id"],
        case_id=row["case_data"]["case_id"],
        kind=row["kind"],
        number=row["number"],
        payload_digest=row["payload_digest"],
        provider_id=row["provider_id"],
        state=project(
            [Observation.model_validate(event) for event in evidence],
            contacted=row["contact_token"] is not None,
            identified=row["provider_id"] is not None,
            attempts=row["attempts"],
        ),
    )


def operations(db: Cursor, invoices: Sequence[dict]) -> dict[UUID, FiscalOperation]:
    """The operations that these invoices of one Business have, in one read."""
    named = [row["operation_id"] for row in invoices if row["operation_id"]]
    if not named:
        return {}
    rows = db.execute(
        "select o.*,array(select e.evidence from public.business_fiscal_observations e"
        "   where e.operation_id=o.id order by e.id) as evidence"
        " from public.business_fiscal_operations o where o.id=any(%s) and o.space_id=%s",
        (named, invoices[0]["space_id"]),
    ).fetchall()
    return {row["id"]: operation_view(row, row["evidence"]) for row in rows}
