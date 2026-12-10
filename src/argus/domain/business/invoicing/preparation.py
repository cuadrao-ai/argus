from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoicing import (
    Invoice,
    InvoiceCalculation,
    InvoiceDraft,
)
from argus.domain.business.fiscal_identity import normalized_ncf, normalized_taxpayer_id
from argus.domain.business.fiscal_sandbox.contracts import Case, digest
from argus.domain.business.fiscal_sandbox.service import Service
from argus.domain.business.workspace import DETAIL_LIMITS

from .store import InvoiceError, Store
from .validation import (
    amounts,
    calculate_invoice,
    draft_errors,
    fiscal_blockers,
    pdf_note,
)


def number(value: str | Decimal) -> int | float:
    exact = Decimal(value)
    wire = float(exact)
    if Decimal(str(wire)) != exact:
        raise InvoiceError("invalid_input", "invoice_amount_precision")
    return int(exact) if exact == exact.to_integral_value() else wire


def _check_draft(data: InvoiceDraft, errors: dict[str, str]) -> InvoiceCalculation:
    errors.update(draft_errors(data))
    for blocker in fiscal_blockers(data):
        errors["currency"] = blocker
    if errors:
        raise InvoiceError("invalid_input", "invoice_not_ready", field_errors=errors)
    calculated = calculate_invoice(data)
    assert (
        calculated is not None
    )  # Invalid quantities, lines and tax basis have field errors.
    return calculated


def _fiscal_details(data: InvoiceDraft, calc: InvoiceCalculation) -> dict[str, Any]:
    """Translate calculated values; the wire format does not redo arithmetic."""
    lines = []
    for index, (item, line) in enumerate(zip(data.items, calc.lines, strict=True), 1):
        detail = {
            "lineNumber": index,
            "itemName": item.description,
            "goodServiceIndicator": 1 if item.classification == "goods" else 2,
            "billingIndicator": line.indicator,
            "quantityItem": number(line.quantity),
            "unitPriceItem": number(line.unit_price),
            "itemAmount": number(line.net),
        }
        if line.unit_measure is not None:
            detail["unitMeasure"] = line.unit_measure
        if Decimal(line.discount):
            detail["discountAmount"] = number(line.discount)
            detail["subDiscounts"] = [
                {"subDiscountRate": "$", "subDiscountAmount": number(line.discount)}
            ]
        lines.append(detail)
    totals = {"totalAmount": number(calc.amounts.total)}
    for bucket in calc.tax_buckets:
        i = bucket.indicator
        if i == 4:
            totals["exemptAmount"] = number(calc.exempt_subtotal)
        else:
            totals.update(
                totalTaxedAmount=number(calc.taxable_subtotal),
                itbisTotal=number(calc.amounts.tax),
            )
            totals[f"i{i}AmountTaxed"] = number(bucket.base)
            totals[f"itbisS{i}"] = number(bucket.rate)
            totals[f"itbis{i}Total"] = number(bucket.tax)
    customer = data.customer_input
    buyer = {
        k: v
        for k, v in (
            ("companyName", customer.name),
            ("rnc", customer.tax_id),
            ("address", customer.address),
        )
        if v
    }
    return {"itemDetails": lines, "totals": totals, **({"buyer": buyer} if buyer else {})}


def fiscal_details(data: InvoiceDraft) -> dict[str, Any]:
    """The reviewed buyer (if present), itemDetails and totals in wire format."""
    return _fiscal_details(data, _check_draft(data, {}))


def issue_payload(
    data: InvoiceDraft, *, number_value: str, expiry: date | None, sender: dict[str, Any]
) -> dict[str, Any]:
    return _issue_payload(data, number_value, expiry, sender, {})


def _issue_payload(
    data: InvoiceDraft,
    number_value: str,
    expiry: date | None,
    sender: dict[str, Any],
    errors: dict[str, str],
) -> dict[str, Any]:
    encf = normalized_ncf(number_value)
    if not encf or encf != number_value or not encf.startswith(data.document_type):
        errors["document_type"] = "allocation_unavailable"
    if data.document_type == "E31" and (
        expiry is None or expiry.isoformat() < data.issued_on
    ):
        errors["document_type"] = "sequence_expiry"
    if not sender.get("rnc") or normalized_taxpayer_id(sender["rnc"]) != sender["rnc"]:
        errors["issuer.tax_id"] = "issuer_mismatch"
    for key, limit in (("companyName", 150), ("address", DETAIL_LIMITS["address"])):
        value = sender.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            errors["issuer.identity"] = "provider_length"
    for key, limit in (("tradename", 150), ("branchOffice", 20)):
        if sender.get(key) and (
            not isinstance(sender[key], str) or len(sender[key]) > limit
        ):
            errors["issuer.identity"] = "provider_length"
    for key in ("province", "municipality"):
        code = sender.get(key)
        if code and not (
            isinstance(code, str)
            and code.isascii()
            and code.isdecimal()
            and len(code) == 6
        ):
            errors["issuer." + key] = "jurisdiction"
    calc = _check_draft(data, errors)
    id_doc: dict[str, Any] = {
        "encf": number_value,
        "incomeType": data.income_type,
        "paymentType": {"cash": 1, "credit": 2}[data.payment_type],
        "taxAmountIndicator": 0,
    }
    if data.payment_type == "credit":
        id_doc["paymentDeadline"] = data.due_on
    if data.terms:
        id_doc["paymentTerm"] = data.terms
    if data.document_type == "E31":
        assert expiry is not None
        id_doc["sequenceDueDate"] = expiry.isoformat()
    issuer_keys = (
        "rnc",
        "companyName",
        "tradename",
        "branchOffice",
        "address",
        "municipality",
        "province",
        "internalInvoiceNumber",
    )
    return {
        "config": {"pdf": {"type": "generic", "note": pdf_note(data)}},
        "idDoc": id_doc,
        "sender": {
            **{k: sender[k] for k in issuer_keys if sender.get(k)},
            "stampDate": data.issued_on,
        },
        **_fiscal_details(data, calc),
    }


def payload(
    data: InvoiceDraft, allocation: Case, issuer: dict[str, Any]
) -> dict[str, Any]:
    """Adapt a proof allocation to the same issue-time fiscal formatter."""
    errors = {}
    if issuer["country"] != "DO":
        errors["issuer.country"] = "jurisdiction"
    sender = allocation.payload["sender"]
    if issuer["business_rnc"] != allocation.issuer:
        errors["issuer.tax_id"] = "issuer_mismatch"
    if (
        issuer["name"] != sender["companyName"]
        or issuer["business_provided_details"].get("address") != sender["address"]
    ):
        errors["issuer.identity"] = "issuer_mismatch"
    raw = allocation.payload["idDoc"].get("sequenceDueDate") or ""
    expiry = None
    if raw and data.document_type == "E31":
        for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
            try:
                expiry = datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                continue
    return _issue_payload(
        data, allocation.number, expiry, {**sender, "rnc": allocation.issuer}, errors
    )


def prepare(
    store: Store,
    service: Service,
    actor: TrustedActor,
    grant: UUID | None,
    invoice_id: UUID,
    expected_version: int,
) -> Invoice:
    service._scope(actor)
    try:
        with store.transaction(actor, grant, write=True) as db:
            row = store.invoice_row(db, actor.space_id, invoice_id)
            store.check_version(
                row, expected_version, {"expected_version": expected_version}
            )
            if row["operation_id"]:
                return store.invoice_view(db, row)
            invoice = store.invoice_view(db, row)
            if amounts(invoice.data) != invoice.amounts:
                raise InvoiceError(
                    "stale_version",
                    "invoice_totals_version_changed",
                    current_version=row["version"],
                )
            if invoice.data.customer_id:
                customer = store.customer_row(
                    db, actor.space_id, invoice.data.customer_id
                )
                if customer["archived"]:
                    raise InvoiceError(
                        "invalid_input",
                        "invoice_not_ready",
                        field_errors={"customer_id": "archived"},
                    )
            allocations = [
                case
                for case in service.cases.values()
                if case.kind == invoice.data.document_type
            ]
            if len(allocations) != 1:
                raise InvoiceError(
                    "invalid_input",
                    "invoice_not_ready",
                    field_errors={"document_type": "allocation_unavailable"},
                )
            allocation = allocations[0]
            issuer = db.execute(
                "select name,country,business_rnc,business_provided_details from public.spaces where id=%s",
                (actor.space_id,),
            ).fetchone()
            prepared_payload = payload(invoice.data, allocation, issuer)
            case = Case.model_validate(
                {
                    **allocation.model_dump(mode="json"),
                    "invoice_id": invoice.id,
                    "invoice_revision_id": invoice.revision_id,
                    "manifest_digest": digest(allocation.model_dump(mode="json")),
                    "document_key": "invoice:" + str(invoice.id),
                    "fixture_revision": str(invoice.revision_id),
                    "fixture_digest": digest(invoice.data.model_dump(mode="json")),
                    "payload": prepared_payload,
                    "payload_digest": digest(prepared_payload),
                }
            )
            operation = service.store.prepare_on(db, actor, grant, case)
            row = db.execute(
                "update public.business_invoices set operation_id=%s,issue_snapshot=%s,updated_at=clock_timestamp() where id=%s returning *",
                (
                    operation.id,
                    Jsonb(
                        {
                            "issuer": issuer,
                            "customer": invoice.data.customer_input.model_dump(
                                mode="json"
                            ),
                            "revision_id": str(invoice.revision_id),
                            "case": case.model_dump(mode="json"),
                        }
                    ),
                    invoice.id,
                ),
            ).fetchone()
            return store.invoice_view(db, row)
    except UniqueViolation:
        raise ActionError("idempotency_conflict", "fiscal_identity_conflict") from None
