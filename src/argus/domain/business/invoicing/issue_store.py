"""One row per attempt to send an invoice, in short transactions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from psycopg import Cursor
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from argus.domain.business.authority import ActionError, Authorization, authorize
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceIssue,
    InvoiceIssuer,
    InvoiceKind,
    InvoiceRepresentation,
    InvoiceReview,
    PrintVerification,
)
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.ledger import today
from argus.domain.idempotency import canonical_digest

from .calculation import invoice_amounts
from .issuance_policy import (
    ACCEPTED,
    CLOSED,
    SendState,
    decision,
    failed_state,
    observed_state,
)
from .issue_payload import issue_payload
from .issue_review import review
from .issue_rows import ISSUE, IssueRow, latest_issue, live
from .numbering import next_number, reclaim_number, reserve_number
from .provider_client import EmissionHint, FiscalProviderError
from .setup import (
    activity,
    require_certificate,
    require_issue,
    require_issuer,
    setup_row,
)
from .store import InvoiceError, Store

#: After this long with no answer a read can show the send as unknown, and a
#: rejection that still comes no longer closes it.
ANSWER_TIME = timedelta(seconds=30)

#: The invoice's last number that was never sent and that no later attempt holds.
#: A rejected number is not here: it is never used again.
_FREED = """
select i.* from public.business_invoice_issues i
 where i.space_id=%s and i.invoice_id=%s and i.issuer=%s and i.kind=%s
 and i.state='not_sent' and i.sequence_consumed is false
 and not exists(select 1 from public.business_invoice_issues o
   where o.issuer=i.issuer and o.number=i.number and o.id<>i.id
     and not (o.state='not_sent' and o.sequence_consumed is false))
 order by i.created_at desc limit 1
"""


def _own_number(
    db: Cursor, invoice: IssueRow, seller: InvoiceIssuer, kind: InvoiceKind, day: date
) -> tuple[IssueRow, str, date | None] | None:
    """The attempt whose number this invoice can use again, with that number and
    its expiry. The caller of a send holds the invoice's lock."""
    space_id = invoice["space_id"]
    freed = db.execute(_FREED, (space_id, invoice["id"], seller.rnc, kind)).fetchone()
    if freed is None:
        return None
    open_number = reclaim_number(db, space_id, seller.rnc, freed["number"], day)
    return None if open_number is None else (freed, *open_number)


def _reviewed(
    db: Cursor, invoice: IssueRow, settings: IssueRow
) -> tuple[InvoiceReview, InvoiceDraft, UUID]:
    revision = db.execute(
        "select id,data,amounts from public.business_invoice_revisions"
        " where invoice_id=%s and space_id=%s and version=%s",
        (invoice["id"], invoice["space_id"], invoice["version"]),
    ).fetchone()
    data = InvoiceDraft.model_validate(revision["data"])
    if (
        data.customer_id is not None
        and Store.customer_row(db, invoice["space_id"], data.customer_id)["archived"]
    ):
        raise InvoiceError(
            "invalid_input", "invoice_not_ready", field_errors={"customer_id": "archived"}
        )
    seller = require_issuer(settings)
    checked = review(invoice["id"], revision["id"], seller, data)
    # The list adds up the saved totals, so they must be the ones that are sent.
    if invoice_amounts(data).model_dump() != revision["amounts"]:
        raise InvoiceError(
            "stale_version",
            "invoice_totals_version_changed",
            current_version=invoice["version"],
        )
    return checked, data, revision["id"]


class IssueStore:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    @contextmanager
    def _cursor(self) -> Iterator[Cursor]:
        with (
            self.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            yield db

    @contextmanager
    def _issuing(
        self, actor: TrustedActor, grant: UUID | None
    ) -> Iterator[tuple[Cursor, Authorization]]:
        with self._cursor() as db:
            auth = authorize(db.connection, actor, grant)
            require_issue(auth)
            yield db, auth

    def review(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID, version: int
    ) -> InvoiceReview:
        with self._issuing(actor, grant) as (db, _):
            row = Store.invoice_row(db, actor.space_id, invoice_id, lock=False)
            Store.check_version(row, version, {})
            if row["operation_id"] or live(latest_issue(db, actor.space_id, invoice_id)):
                raise InvoiceError("stale_version", "invoice_already_prepared")
            settings = setup_row(db, actor.space_id)
            checked, data, _ = _reviewed(db, row, settings)
            require_certificate(settings)
            seller, kind, day = checked.representation.seller, data.document_type, today()
            if _own_number(db, row, seller, kind, day) is None:
                next_number(db, actor.space_id, seller.rnc, kind, day)
            return checked

    def claim(
        self,
        actor: TrustedActor,
        grant: UUID | None,
        invoice_id: UUID,
        body: InvoiceIssue,
    ) -> IssueRow | None:
        """The one permit to contact the service, or None when it is already given.
        The number lock lives in this transaction, which ends before the contact."""
        with self._issuing(actor, grant) as (db, auth):
            row = Store.invoice_row(db, actor.space_id, invoice_id)
            Store.check_version(row, body.expected_version, {})
            latest = latest_issue(db, actor.space_id, invoice_id)
            if live(latest):
                if latest["review_digest"] != body.digest:
                    raise InvoiceError("stale_version", "invoice_review_changed")
                return None
            if row["operation_id"]:
                raise InvoiceError("stale_version", "invoice_already_prepared")
            settings = setup_row(db, actor.space_id, lock=True)
            checked, data, revision_id = _reviewed(db, row, settings)
            if checked.digest != body.digest:
                raise InvoiceError("stale_version", "invoice_review_changed")
            require_certificate(settings)
            seller, kind, day = checked.representation.seller, data.document_type, today()
            own = _own_number(db, row, seller, kind, day)
            freed, number, expiry = own or (
                None,
                *reserve_number(db, actor.space_id, seller.rnc, kind, day),
            )
            invoice = checked.representation.model_copy(
                update={"number": number, "sequence_expires_on": expiry}
            )
            # An unchanged invoice goes out again as the same bytes.
            payload = (
                freed["payload"]
                if freed and freed["review_digest"] == checked.digest
                else issue_payload(invoice, data, reference=uuid4().hex[:20])
            )
            claimed = db.execute(
                "insert into public.business_invoice_issues"
                " (space_id,invoice_id,revision_id,company_id,issuer,kind,number,"
                "review_digest,payload,representation,actor)"
                " values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *",
                (
                    actor.space_id,
                    invoice_id,
                    revision_id,
                    settings["company_id"],
                    seller.rnc,
                    kind,
                    number,
                    checked.digest,
                    Jsonb(payload),
                    Jsonb(invoice.model_dump(mode="json")),
                    Jsonb(auth.provenance.model_dump(mode="json")),
                ),
            ).fetchone()
        return {**claimed, "first_contact": freed is None}

    def latest(
        self, actor: TrustedActor, grant: UUID | None, invoice_id: UUID
    ) -> IssueRow | None:
        with self._issuing(actor, grant) as (db, _):
            return latest_issue(db, actor.space_id, invoice_id)

    def named_by(self, hint: EmissionHint) -> list[IssueRow]:
        """The attempts a callback can be about: the one that holds the document,
        else every send of that number whose document is not known, newest first."""
        with self._cursor() as db:
            return db.execute(
                ISSUE + " where i.kind=%(kind)s and i.number=%(number)s"
                " and (%(issuer)s::text is null or i.issuer=%(issuer)s)"
                " and (i.provider_document_id=%(document)s or (i.provider_document_id is null"
                "  and i.state in ('sending','unknown')))"
                " order by i.provider_document_id nulls last,i.created_at desc",
                {
                    "kind": hint.kind,
                    "number": hint.number,
                    "issuer": hint.issuer,
                    "document": hint.document_id,
                },
            ).fetchall()

    @contextmanager
    def _outcome(self, row: IssueRow) -> Iterator[tuple[Cursor, IssueRow]]:
        """The attempt as it stands, locked while one answer is applied to it."""
        with self._cursor() as db:
            current = db.execute(
                "select *,clock_timestamp()-created_at as age"
                " from public.business_invoice_issues where id=%s for update",
                (row["id"],),
            ).fetchone()
            if current is None:
                raise ActionError("not_found", "business_record_not_found")
            yield db, current

    @staticmethod
    def _settle(
        db: Cursor,
        current: IssueRow,
        state: SendState,
        *,
        diagnostic: str | None,
        ever_unknown: bool = False,
        consumed: bool | None = None,
        provider_id: str | None = None,
        representation: InvoiceRepresentation | None = None,
    ) -> None:
        db.execute(
            "update public.business_invoice_issues set state=%s,diagnostic=%s,"
            " ever_unknown=ever_unknown or %s,sequence_consumed=coalesce(%s,sequence_consumed),"
            " provider_document_id=coalesce(provider_document_id,%s),"
            " representation=coalesce(%s,representation) where id=%s",
            (
                state,
                diagnostic,
                ever_unknown or state == "unknown",
                consumed,
                provider_id,
                Jsonb(representation.model_dump(mode="json")) if representation else None,
                current["id"],
            ),
        )
        # One answer is one line in the feed, and an acceptance includes the send.
        if state in ACCEPTED and current["state"] not in ACCEPTED:
            event = "invoice_accepted"
        elif provider_id is not None and current["provider_document_id"] is None:
            event = "invoice_sent"
        else:
            return
        activity(db, current["space_id"], current["actor"], event, current["id"])

    def failed(self, claim: IssueRow, error: FiscalProviderError, *, first: bool) -> None:
        """A send that returned no document."""
        with self._outcome(claim) as (db, current):
            if (
                current["state"] not in ("sending", "unknown")
                or current["provider_document_id"] is not None
                or current["ever_unknown"]
            ):
                return
            state, consumed = failed_state(
                error.code,
                no_document=error.no_document,
                # After a read marked the send, a taken number can be its own.
                first_contact=first and current["state"] == "sending",
            )
            self._settle(db, current, state, diagnostic=error.code, consumed=consumed)

    def unknown(self, row: IssueRow, reason: str) -> None:
        """The answer to the send is lost."""
        with self._outcome(row) as (db, current):
            if current["state"] in ("sending", "waiting", "unknown"):
                self._settle(db, current, "unknown", diagnostic=reason)

    def unconfirmed(self, row: IssueRow) -> None:
        """A read found no document yet. The answer to the send can still come, so
        ``ever_unknown`` stays as it is."""
        with self._cursor() as db:
            db.execute(
                "update public.business_invoice_issues"
                " set state='unknown',diagnostic='awaiting_confirmation' where id=%s"
                " and state in ('sending','unknown') and provider_document_id is null",
                (row["id"],),
            )

    def observe(
        self,
        row: IssueRow,
        *,
        provider_id: str,
        legal: str,
        processing: str,
        consumed: bool | None,
        evidence: dict[str, Any],
        diagnostic: str | None,
        verification: PrintVerification | None,
    ) -> SendState:
        """Apply what the service says about the attempt's own document."""
        if decision(legal, processing) is None:
            # Until then the service reports the number as free, and then as used.
            consumed = None
        with self._outcome(row) as (db, current):
            if current["provider_document_id"] not in (None, provider_id):
                raise InvoiceError("stale_version", "invoice_observation_conflict")
            db.execute(
                "insert into public.business_invoice_issue_observations(space_id,issue_id,digest,evidence)"
                " values(%s,%s,%s,%s) on conflict do nothing",
                (row["space_id"], row["id"], canonical_digest(evidence), Jsonb(evidence)),
            )
            if current["state"] in CLOSED:
                self._number_used(db, current, consumed)
                return current["state"]
            late = (
                current["ever_unknown"]
                or current["state"] == "unknown"
                or (current["state"] == "sending" and current["age"] > ANSWER_TIME)
            )
            state = observed_state(current["state"], legal, processing, ever_unknown=late)
            printed = InvoiceRepresentation.model_validate(current["representation"])
            add_proof = (
                state in ACCEPTED
                and verification is not None
                and printed.verification is None
            )
            self._settle(
                db,
                current,
                state,
                diagnostic=current["diagnostic"]
                if current["state"] in ACCEPTED
                else diagnostic,
                ever_unknown=late,
                consumed=current["sequence_consumed"] or consumed,
                provider_id=provider_id,
                representation=printed.model_copy(update={"verification": verification})
                if add_proof
                else None,
            )
            return state

    @staticmethod
    def _number_used(db: Cursor, current: IssueRow, consumed: bool | None) -> None:
        """A later report that a rejected attempt did use its number."""
        if consumed:
            db.execute(
                "update public.business_invoice_issues set sequence_consumed=true"
                " where id=%s and state='rejected' and sequence_consumed is not true",
                (current["id"],),
            )

    def archive(self, row: IssueRow, provider_id: str, pdf: bytes, xml: bytes) -> None:
        with self._cursor() as db:
            db.execute(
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

    def originals(
        self,
        actor: TrustedActor,
        grant: UUID | None,
        invoice_id: UUID,
        *,
        to_send: bool = False,
    ) -> tuple[bytes, bytes]:
        """The archived PDF and XML of an accepted invoice, checked as they were saved."""
        with self._cursor() as db:
            auth = authorize(db.connection, actor, grant)
            auth.require("download")
            if to_send:
                require_issue(auth)
            row = db.execute(
                "select a.pdf,a.xml,a.pdf_sha256,a.xml_sha256 from public.business_invoice_archive a"
                " join public.business_invoice_issues i on i.id=a.issue_id and i.space_id=a.space_id"
                " where i.space_id=%s and i.invoice_id=%s"
                " and i.state in ('accepted','accepted_conditional')",
                (actor.space_id, invoice_id),
            ).fetchone()
        if row is None:
            raise ActionError("not_found", "business_record_not_found")
        for kind in ("pdf", "xml"):
            if sha256(row[kind]).hexdigest() != row[f"{kind}_sha256"]:
                raise InvoiceError("stale_version", "invoice_artifact_unavailable")
        return row["pdf"], row["xml"]
