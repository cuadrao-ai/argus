"""Whether sending invoices is wired in this process."""

from __future__ import annotations

from fastapi import FastAPI, Request

from argus.api.dependencies import _production_like_environment
from argus.domain.business.invoicing.config import ProviderSettings, Settings
from argus.domain.business.invoicing.issue_service import IssueService
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.provider_client import FiscalProvider


def issue_service(request: Request) -> IssueService | None:
    """The one read of whether an invoice can be sent from here."""
    return getattr(request.app.state, "invoice_issuer", None)


def local_mail_port(request: Request) -> int | None:
    return getattr(request.app.state, "invoice_local_smtp_port", None)


def start_issuance(app: FastAPI) -> None:
    if not Settings().enabled:
        return
    settings = ProviderSettings()
    access = settings.access()
    if access is None:
        return
    if settings.invoice_local_smtp_port and _production_like_environment():
        raise RuntimeError("CUADRAO_INVOICE_LOCAL_SMTP_PORT is local only.")
    if getattr(app.state, "fiscal_sandbox", None) is not None:
        raise RuntimeError("invoice_adapter_conflict")
    pool = getattr(app.state, "financial_accounts_pool", None)
    if pool is None:
        raise RuntimeError("invoice_durable_store_required")
    app.state.invoice_issuer = IssueService(
        IssueStore(pool),
        FiscalProvider.connect(access),
        settings.fiscal_callback_secret.get_secret_value(),
    )
    app.state.invoice_local_smtp_port = settings.invoice_local_smtp_port


def stop_issuance(app: FastAPI) -> None:
    app.state.invoice_issuer = None
    app.state.invoice_local_smtp_port = None
