"""Whether sending invoices is wired in this process. It can only be wired on a
developer's own machine."""

from __future__ import annotations

from fastapi import FastAPI, Request

from argus.api.dependencies import _production_like_environment
from argus.domain.business.invoicing.config import LocalProviderSettings, Settings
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
    settings = LocalProviderSettings()
    if not settings.fiscal_provider_origin:
        return
    if (
        settings.environment.lower() not in {"dev", "local"}
        or _production_like_environment()
    ):
        raise RuntimeError("invoice_sandbox_local_only")
    if getattr(app.state, "fiscal_sandbox", None) is not None:
        raise RuntimeError("invoice_adapter_conflict")
    pool = getattr(app.state, "financial_accounts_pool", None)
    if pool is None:
        raise RuntimeError("invoice_durable_store_required")
    provider = FiscalProvider.sandbox(
        settings.fiscal_provider_origin,
        settings.fiscal_provider_token,
        settings.fiscal_provider_artifact_host,
    )
    app.state.invoice_issuer = IssueService(
        IssueStore(pool), provider, settings.fiscal_callback_secret.get_secret_value()
    )
    app.state.invoice_local_smtp_port = settings.invoice_local_smtp_port


def stop_issuance(app: FastAPI) -> None:
    app.state.invoice_issuer = None
    app.state.invoice_local_smtp_port = None
