"""Versioned Business routes."""

from __future__ import annotations

from fastapi import APIRouter, Request

from argus.api.dependencies import problem
from argus.api.routers.business import router as business_router
from argus.api.routers.business_activity import router as business_activity_router
from argus.api.routers.business_customers import router as business_customers_router
from argus.api.routers.business_drafts import router as business_drafts_router
from argus.api.routers.business_export import router as business_export_router
from argus.api.routers.business_fiscal import router as business_fiscal_router
from argus.api.routers.business_fiscal_operations import (
    router as business_fiscal_operations_router,
)
from argus.api.routers.business_invoice_issuance import (
    router as business_invoice_issuance_router,
)
from argus.api.routers.business_invoice_issuance import (
    webhook as business_invoice_webhook_router,
)
from argus.api.routers.business_invoices import router as business_invoices_router
from argus.api.routers.business_lifecycle import router as business_lifecycle_router
from argus.api.routers.business_manual import router as business_manual_router
from argus.api.routers.business_month_close import (
    open_items_router as business_open_items_router,
)
from argus.api.routers.business_month_close import router as business_month_close_router
from argus.api.routers.business_parts import router as business_parts_router
from argus.api.routers.business_receipt_documents import (
    router as business_receipt_documents_router,
)
from argus.api.routers.business_receipt_preview import router as receipt_preview_router
from argus.api.routers.business_transfer import router as business_transfer_router
from argus.api.routers.email_intake import router as business_email_router
from argus.api.routers.email_intake import webhook_router as resend_webhook_router
from argus.api.routers.whatsapp import link_router as whatsapp_link_router
from argus.api.routers.whatsapp import webhook_router as whatsapp_webhook_router
from argus.domain.idempotency import validate_idempotency_key

router = APIRouter(prefix="/api/v1", tags=["financial-accounts"])


def _required_idempotency_key(request: Request, raw: str | None) -> str:
    state, key = validate_idempotency_key(raw)
    if state == "ok" and key is not None:
        return key
    if state == "invalid":
        raise problem(
            request,
            status_code=422,
            code="validation_error",
            title="Validation Error",
            detail="Idempotency-Key must be 1-128 visible ASCII characters with no whitespace.",
        )
    raise problem(
        request,
        status_code=400,
        code="idempotency_key_required",
        title="Idempotency Key Required",
        detail="This request requires an Idempotency-Key header.",
    )


router.include_router(whatsapp_webhook_router)
router.include_router(whatsapp_link_router)
router.include_router(business_router)
router.include_router(receipt_preview_router)
router.include_router(business_lifecycle_router)
router.include_router(business_transfer_router)
router.include_router(business_parts_router)
router.include_router(business_receipt_documents_router)
router.include_router(business_drafts_router)
router.include_router(business_manual_router)
router.include_router(resend_webhook_router)
router.include_router(business_email_router)

router.include_router(business_export_router)
router.include_router(business_month_close_router)
router.include_router(business_open_items_router)
router.include_router(business_activity_router)
router.include_router(business_fiscal_router)
router.include_router(business_fiscal_operations_router)
router.include_router(business_customers_router)
# Before the invoices router, whose /{invoice_id} would match /setup.
router.include_router(business_invoice_issuance_router)
router.include_router(business_invoice_webhook_router)
router.include_router(business_invoices_router)
