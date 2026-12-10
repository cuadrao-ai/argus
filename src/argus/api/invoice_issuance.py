"""The explicit local-only adapter wiring for invoice issuance."""

from fastapi import FastAPI, Request

from argus.domain.business.invoicing.config import LocalProviderSettings, Settings


def issue_service(request: Request):
    return getattr(request.app.state, "invoice_issuer", None)


def start_issuance(app: FastAPI) -> None:
    if not Settings().enabled:
        return
    settings = LocalProviderSettings()
    if not settings.fiscal_provider_origin:
        return
    if settings.environment.lower() not in {"dev", "local"}:
        raise RuntimeError("invoice_sandbox_local_only")
    if getattr(app.state, "fiscal_sandbox", None) is not None:
        raise RuntimeError("invoice_adapter_conflict")
    from argus.domain.business.invoicing.issue_service import IssueService
    from argus.domain.business.invoicing.issue_store import IssueStore
    from argus.domain.business.invoicing.provider_client import FiscalProvider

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
