"""Short transactions for reviewed snapshots, one contact and legal observations."""

from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from psycopg import Cursor
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from argus.domain.business.authority import ActionError, authorize
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceIssuance,
    InvoiceIssue,
    InvoiceRepresentation,
    InvoiceReview,
    PrintVerification,
)
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.fiscal_sandbox.contracts import digest
from argus.domain.business.ledger import today

from .geography import fiscal_location
from .issuance_policy import ACCEPTED, TERMINAL, observed_state
from .issue_review import public_draft, review
from .numbering import reserve_number
from .preparation import issue_payload
from .setup import activity, certificate_on, require_issue, setup_row
from .store import InvoiceError, Store

IssueRow = dict[str, Any]


def issue_row(db: Cursor, invoice_id: UUID, space_id: UUID) -> IssueRow | None:
    return db.execute(
        "select i.*,exists(select 1 from public.business_invoice_archive a where a.issue_id=i.id)"
        " as artifacts_ready from public.business_invoice_issues i"
        " where i.invoice_id=%s and i.space_id=%s",
        (invoice_id, space_id),
    ).fetchone()


def issuance_view(row: IssueRow) -> InvoiceIssuance:
    return InvoiceIssuance(
        state=row["state"],
        number=row["number"],
        diagnostic=row["diagnostic"],
        representation=row["representation"],
        artifacts_ready=row["artifacts_ready"],
    )


def _review_draft(
    db: Cursor, invoice: IssueRow, setup: IssueRow
) -> tuple[InvoiceReview, InvoiceDraft]:
    revision = db.execute(
        "select id as revision_id,data from public.business_invoice_revisions"
        " where invoice_id=%s and space_id=%s and version=%s",
        (invoice["id"], invoice["space_id"], invoice["version"]),
    ).fetchone()
    data = InvoiceDraft.model_validate(revision["data"])
    return review({**invoice, **revision}, setup, data), data


def _sender(seller: InvoiceRepresentation) -> dict[str, Any]:
    source = seller.seller
    return {
        "rnc": source.rnc,
        "companyName": source.legal_name,
        "tradename": source.trade_name,
        "address": source.address,
        **fiscal_location("DO", source.province_code, source.municipality_code),
        **({"branchOffice": source.branch} if source.branch else {}),
    }


class IssueStore:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def review(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID, version: int
    ) -> InvoiceReview:
        with (
            self.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            require_issue(authorize(conn, actor, grant))
            row = Store.invoice_row(db, actor.space_id, invoice_id, lock=False)
            Store.check_version(row, version, {})
            if row["operation_id"] or issue_row(db, invoice_id, actor.space_id):
                raise InvoiceError("stale_version", "invoice_already_prepared")
            checked, _ = _review_draft(db, row, setup_row(db, actor.space_id))
            return checked

    def claim(
        self,
        actor: TrustedActor,
        grant: UUID | None,
        invoice_id: UUID,
        body: InvoiceIssue,
    ) -> IssueRow | None:
        with (
            self.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            auth = authorize(conn, actor, grant)
            require_issue(auth)
            row = Store.invoice_row(db, actor.space_id, invoice_id)
            Store.check_version(row, body.expected_version, {})
            prior = issue_row(db, invoice_id, actor.space_id)
            if prior is not None:
                if prior["review_digest"] != body.digest:
                    raise InvoiceError("stale_version", "invoice_review_changed")
                return None
            if row["operation_id"]:
                raise InvoiceError("stale_version", "invoice_already_prepared")
            setup = setup_row(db, actor.space_id, lock=True)
            checked, data = _review_draft(db, row, setup)
            if checked.digest != body.digest:
                raise InvoiceError("stale_version", "invoice_review_changed")
            certificate = certificate_on(setup)
            day = today()
            if (
                certificate is None
                or certificate.expires_on < day
                or setup["certificate_claim"]
            ):
                raise InvoiceError("invalid_input", "invoice_certificate_required")
            seller = checked.representation.seller
            number, expiry = reserve_number(
                db, actor.space_id, seller.rnc, data.document_type, day
            )
            if expiry is not None and expiry < date.fromisoformat(data.issued_on):
                raise InvoiceError("invalid_input", "invoice_range_invalid")
            representation = checked.representation.model_copy(
                update={"number": number, "sequence_expires_on": expiry}
            )
            payload = issue_payload(
                public_draft(data),
                number_value=number,
                expiry=expiry,
                sender={
                    **_sender(representation),
                    "internalInvoiceNumber": uuid4().hex[:20],
                },
            )
            claim = db.execute(
                "insert into public.business_invoice_issues"
                " (space_id,invoice_id,revision_id,company_id,issuer,kind,number,review_digest,payload,representation,actor)"
                " select i.space_id,i.id,r.id,%s,%s,%s,%s,%s,%s,%s,%s"
                " from public.business_invoices i join public.business_invoice_revisions r"
                " on r.invoice_id=i.id and r.version=i.version where i.space_id=%s and i.id=%s returning *",
                (
                    setup["company_id"],
                    seller.rnc,
                    data.document_type,
                    number,
                    checked.digest,
                    Jsonb(payload),
                    Jsonb(representation.model_dump(mode="json")),
                    Jsonb(auth.provenance.model_dump(mode="json")),
                    actor.space_id,
                    invoice_id,
                ),
            ).fetchone()
            activity(db, actor.space_id, claim["actor"], "invoice_sent", claim["id"])
        return claim

    def read_for_reconciliation(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
    ) -> IssueRow | None:
        with (
            self.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            require_issue(authorize(conn, actor, grant))
            return issue_row(db, invoice_id, actor.space_id)

    def by_number(self, issuer: str, number: str) -> IssueRow | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as db:
            return db.execute(
                "select i.*,exists(select 1 from public.business_invoice_archive a where a.issue_id=i.id)"
                " as artifacts_ready from public.business_invoice_issues i where i.issuer=%s and i.number=%s",
                (issuer, number),
            ).fetchone()

    def unknown(self, issue_id: UUID, reason: str) -> None:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute(
                "update public.business_invoice_issues set ever_unknown=true,diagnostic=%s,"
                " state=case when state='sending' then 'unknown' else state end"
                " where id=%s and state in ('sending','waiting','unknown')",
                (reason, issue_id),
            )

    def observe(
        self,
        row: IssueRow,
        *,
        provider_id: str,
        legal: str,
        evidence: dict[str, Any],
        diagnostic: str | None,
        verification: PrintVerification | None,
    ) -> str:
        with (
            self.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            current = db.execute(
                "select * from public.business_invoice_issues where id=%s for update",
                (row["id"],),
            ).fetchone()
            if current is None:
                raise ActionError("not_found", "business_record_not_found")
            known = current["provider_document_id"]
            if known is not None and known != provider_id:
                raise InvoiceError("stale_version", "invoice_observation_conflict")
            unknown_already = current["ever_unknown"] or (
                current["state"] == "sending"
                and db.execute("select clock_timestamp() as now").fetchone()["now"]
                - current["created_at"]
                > timedelta(seconds=30)
            )
            state = observed_state(current["state"], legal, ever_unknown=unknown_already)
            db.execute(
                "insert into public.business_invoice_issue_observations(space_id,issue_id,digest,evidence)"
                " values(%s,%s,%s,%s) on conflict do nothing",
                (row["space_id"], row["id"], digest(evidence), Jsonb(evidence)),
            )
            projection = InvoiceRepresentation.model_validate(current["representation"])
            if (
                state in ACCEPTED
                and verification is not None
                and projection.verification is None
            ):
                projection = projection.model_copy(update={"verification": verification})
            db.execute(
                "update public.business_invoice_issues set state=%s,provider_document_id=%s,"
                " ever_unknown=%s,diagnostic=%s,representation=%s where id=%s",
                (
                    state,
                    provider_id,
                    unknown_already or state == "unknown",
                    current["diagnostic"] if current["state"] in TERMINAL else diagnostic,
                    Jsonb(projection.model_dump(mode="json")),
                    row["id"],
                ),
            )
            if current["state"] not in ACCEPTED and state in ACCEPTED:
                activity(
                    db, row["space_id"], current["actor"], "invoice_accepted", row["id"]
                )
            return state

    def archive(self, row: IssueRow, provider_id: str, pdf: bytes, xml: bytes) -> None:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute(
                "insert into public.business_invoice_archive(space_id,issue_id,pdf,xml,pdf_sha256,xml_sha256)"
                " select i.space_id,i.id,%s,%s,%s,%s from public.business_invoice_issues i"
                " where i.id=%s and i.provider_document_id=%s and i.state in ('accepted','accepted_conditional')"
                " on conflict(issue_id) do nothing",
                (
                    pdf,
                    xml,
                    sha256(pdf).hexdigest(),
                    sha256(xml).hexdigest(),
                    row["id"],
                    provider_id,
                ),
            )
