from __future__ import annotations

import functools
import os
from contextlib import ExitStack, asynccontextmanager
from typing import get_args

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic_core import ErrorType
from starlette.exceptions import HTTPException as FrameworkHTTPException

from argus.api import state as api_state
from argus.api.age_confirmation import age_confirmation_response_code
from argus.api.apple_sign_in import AppleCaptureFlagGateMiddleware
from argus.api.body_limits import keep_answer, own_refusal
from argus.api.dependencies import (
    RequestIdMiddleware,
    http_error_body,
    validate_startup_configuration,
    validation_problem_body,
)
from argus.api.request_access import RequestAccessLogMiddleware
from argus.domain.business.authority import request_authority
from argus.domain.ingestion.whatsapp.config import validate_whatsapp_startup
from argus.domain.request_reads import request_reads
from argus.llm.openrouter_key_policy import validate_hosted_openrouter_configuration
from argus.log_sink import configure_logging

configure_logging()

DEFAULT_CORS_ALLOW_ORIGINS = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
)


@functools.lru_cache(maxsize=16)
def _cors_allow_origins_for(configured: str) -> tuple[str, ...]:
    extra_origins = [
        origin.strip()
        for origin in configured.replace("\n", ",").split(",")
        if origin.strip()
    ]
    return tuple(dict.fromkeys([*DEFAULT_CORS_ALLOW_ORIGINS, *extra_origins]))


def cors_allow_origins() -> list[str]:
    configured = os.getenv("CUADRAO_CORS_ALLOW_ORIGINS", "")
    return list(_cors_allow_origins_for(configured))


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_startup_configuration()
    validate_hosted_openrouter_configuration()
    validate_whatsapp_startup(webhook=True)
    from argus.api.financial_accounts import (
        start_financial_accounts,
        stop_financial_accounts,
    )

    with ExitStack() as resources:
        resources.callback(stop_financial_accounts, app)
        start_financial_accounts(app)
        from argus.api.fiscal_operations import start_fiscal, stop_fiscal

        start_fiscal(app)
        from argus.api.invoice_issuance import start_issuance, stop_issuance

        resources.callback(stop_issuance, app)
        start_issuance(app)
        from argus.api.profile_images import start_profile_images, stop_profile_images

        start_profile_images(app)
        from argus.api.ingestion import start_ingestion, stop_ingestion

        start_ingestion(app)
        from argus.api.bank_matching import start_bank_matching, stop_bank_matching

        start_bank_matching(app)
        from argus.api.email_intake import start_email_intake, stop_email_intake

        start_email_intake(app)
        from argus.api.apple_sign_in import start_apple_sign_in, stop_apple_sign_in

        start_apple_sign_in(app)
        from argus.api.whatsapp_key_notice import (
            start_whatsapp_key_notice,
            stop_whatsapp_key_notice,
        )

        start_whatsapp_key_notice(app)
        try:
            yield
        finally:
            await stop_whatsapp_key_notice(app)
            stop_apple_sign_in(app)
            await stop_email_intake(app)
            stop_ingestion(app)
            stop_bank_matching(app)
            stop_profile_images(app)
            await stop_fiscal(app)


async def http_exception_handler(request: Request, exc: FrameworkHTTPException):  # type: ignore[no-untyped-def]
    exc = own_refusal(request, exc)
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        body = exc.detail
    else:
        body = http_error_body(request, exc.status_code, exc.detail)

    origin = request.headers.get("origin")
    headers = dict(exc.headers or {})
    if origin in cors_allow_origins():
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
    return keep_answer(
        request, JSONResponse(body, status_code=exc.status_code, headers=headers)
    )


async def validation_exception_handler(  # type: ignore[no-untyped-def]
    request: Request,
    exc: RequestValidationError,
):
    if request.method == "POST" and request.url.path == "/api/v1/business/receipts":
        fields = {
            "header",
            "query",
            "body",
            "path",
            "x-document-filename",
            "x-extraction-consent",
            "idempotency-key",
            "x-business-grant",
        }
        for error in exc.errors():
            location = ".".join(
                part.lower()
                if isinstance(part, str) and part.lower() in fields
                else "unknown"
                for part in error.get("loc", ())
            )
            error_type = error.get("type")
            logger.warning(
                "receipt_upload_validation_failed field={} type={}",
                location or "unknown",
                error_type if error_type in get_args(ErrorType) else "unknown",
            )
    body = validation_problem_body(
        getattr(request.state, "request_id", api_state.store.new_id()),
        exc.errors(),
    )
    code = age_confirmation_response_code(exc.errors())
    if code is not None:
        body["code"] = code

    origin = request.headers.get("origin")
    headers: dict[str, str] = {}
    if origin in cors_allow_origins():
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
    return keep_answer(request, JSONResponse(body, status_code=422, headers=headers))


#: Requests that only read under a method that may write, by method and path.
#: Each one is proven to write nothing before it is listed here.
READ_ONLY_REQUESTS = frozenset(
    {("POST", "/api/v1/business/reports/export/preview")}
)


class BusinessRequestAuthorityMiddleware:
    """Each request proves the caller's Business authority once for its reads,
    and a request that only reads, a GET or one of ``READ_ONLY_REQUESTS``,
    reads each Business fact once."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method")
        with ExitStack() as request:
            request.enter_context(request_authority())
            # A request that may write reads every fact when it needs it.
            only_reads = (
                method in ("GET", "HEAD") or (method, scope.get("path")) in READ_ONLY_REQUESTS
            )
            request.enter_context(request_reads(keep=only_reads))
            await self.app(scope, receive, send)


def add_core_middleware_and_handlers(app: FastAPI) -> None:
    app.add_middleware(BusinessRequestAuthorityMiddleware)
    app.add_middleware(AppleCaptureFlagGateMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_allow_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # The web names a downloaded file the way the server named it, and
        # sends a list's ETag back to ask whether it changed.
        expose_headers=[
            "Content-Disposition",
            "ETag",
            "Retry-After",
            "Server-Timing",
            "X-Request-Id",
        ],
    )
    app.add_exception_handler(HTTPException, http_exception_handler)
    # The framework's own 413 is not a ``fastapi.HTTPException``.
    app.add_exception_handler(413, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    # Last so this wraps every other middleware and sees the final status.
    app.add_middleware(RequestAccessLogMiddleware)
