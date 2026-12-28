from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from loguru import logger
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from argus.api import state as api_state
from argus.api.account_access import (
    AdmissionPolicy,
    account_context,
    registered_account_context,
    store_account_context,
)
from argus.api.body_limits import TOO_LARGE, is_framework_refusal
from argus.api.browser_cookies import set_browser_cookie
from argus.api.browser_session import REFRESH_COOKIE_MAX_AGE, renew_browser_token
from argus.api.request_identity import (
    AccountFactsUnavailable,
    Admitted,
    DeletionRequester,
    Door,
    Refused,
    resolve_identity,
)
from argus.api.schemas import User
from argus.api.server_timing import AUTH, AUTH_RENEW, timed
from argus.domain.brand import BRAND_NAME
from argus.domain.supabase_gateway import apply_profile_repair
from argus.observability.envelope import capture_exception
from argus.observability.product_events import actor_hash_for_user


def validate_startup_configuration() -> None:
    enabled_flags = [
        name
        for name in (
            "NEXT_PUBLIC_MOCK_AUTH",
            "CUADRAO_MOCK_AUTH",
            "ARGUS_DEV_ENDPOINTS_ENABLED",
        )
        if os.getenv(name, "").strip().lower() == "true"
    ]
    if not enabled_flags:
        return
    environments = {
        value
        for name in ("APP_ENV", "ENVIRONMENT", "ARGUS_ENV", "ARGUS_APP_ENV")
        if (value := os.getenv(name, "").strip().lower())
    }
    local = bool(environments) and environments <= {
        "local",
        "development",
        "dev",
        "test",
        "local-smoke",
    }
    hosted = os.getenv("RENDER", "").strip().lower() == "true" or bool(
        os.getenv("RENDER_SERVICE_ID", "").strip()
    )
    if not local or hosted:
        reason = "local_environment_required_for_" + ",".join(enabled_flags)
        logger.error("startup_config_refused{{reason={}}}", reason)
        raise RuntimeError(reason)


def _json_safe_validation_error(value: Any) -> Any:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, BaseException):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): _json_safe_validation_error(nested) for key, nested in value.items()
        }
    if isinstance(value, list | tuple):
        return [_json_safe_validation_error(nested) for nested in value]
    return str(value)


def validation_problem_body(
    request_id: str,
    errors: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "type": "https://api.argus.app/problems/validation-error",
        "title": "Validation Error",
        "status": 422,
        "detail": "The request body or parameters did not match the API contract.",
        "code": "validation_error",
        "request_id": request_id,
        "context": {
            "errors": [
                {
                    str(key): _json_safe_validation_error(value)
                    for key, value in error.items()
                    # `input` holds the submitted value, so the answer leaves it out.
                    if key != "input"
                }
                for error in errors
            ]
        },
    }


def http_error_body(request: Request, status: int, detail: object) -> dict[str, Any]:
    return {
        "type": "https://api.argus.app/problems/http-error",
        "title": "Request Failed",
        "status": status,
        "detail": str(detail),
        "code": "http_error",
        "request_id": request.state.request_id,
    }


_PLAIN_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _callers_request_id(request: Request) -> str | None:
    """The one read of the header. The id goes into log lines and answers."""
    sent = request.headers.get("x-request-id")
    return sent if sent and _PLAIN_REQUEST_ID.fullmatch(sent) else None


class RequestIdMiddleware:
    """Names each request, answers an unhandled failure with a problem body, and
    words the framework's own 413. Everything else passes straight through."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request_id = (
            getattr(request.state, "request_id", None)
            or _callers_request_id(request)
            or api_state.store.new_id()
        )
        request.state.request_id = request_id
        started = replaced = False

        async def send_named(message: Message) -> None:
            nonlocal started, replaced
            if replaced:
                return
            if message["type"] == "http.response.start":
                if is_framework_refusal(message):
                    await _own_answer(request)(scope, receive, send_named)
                    replaced = True
                    return
                started = True
                headers = MutableHeaders(scope=message)
                renewed = getattr(request.state, "renewed_browser_session", None)
                if renewed is not None and message["status"] < 400:
                    response = Response()
                    response.raw_headers = headers.raw
                    _apply_auth_session_cookies(request, response, renewed)
                headers["X-Request-Id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_named)
            if not started:
                raise RuntimeError("No response returned.")
        except Exception as error:
            if started:
                raise
            response = _internal_error(request, request_id, error)
            await response(scope, receive, send_named)


def _own_answer(request: Request) -> Response:
    return getattr(request.state, "answer", None) or JSONResponse(
        http_error_body(request, 413, TOO_LARGE), status_code=413
    )


def _internal_error(request: Request, request_id: str, error: Exception) -> JSONResponse:
    route = request.scope.get("route")
    account = getattr(request.state, "account_context", None)
    capture_exception(
        error,
        route=getattr(route, "path", None) or "unmatched",
        actor_hash=actor_hash_for_user(getattr(account, "user_id", None)),
    )
    logger.exception(
        "Unexpected API failure",
        request_id=request_id,
        method=request.method,
        status_code=500,
    )
    return JSONResponse(
        {
            "type": "https://api.argus.app/problems/internal-error",
            "title": "Internal Error",
            "status": 500,
            "detail": "An unexpected error occurred. Please try again.",
            "code": "internal_error",
            "request_id": request_id,
        },
        status_code=500,
    )


def problem(
    request: Request,
    *,
    status_code: int,
    code: str,
    title: str,
    detail: str,
    context: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> HTTPException:
    body = {
        "type": f"https://api.argus.app/problems/{code.replace('_', '-')}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "code": code,
        "request_id": request.state.request_id,
    }
    if context:
        body["context"] = context
    return HTTPException(status_code=status_code, detail=body, headers=headers)


def private_alpha_access_problem(request: Request) -> HTTPException:
    return problem(
        request,
        status_code=403,
        code="private_alpha_access_required",
        title="Private Alpha Access",
        detail=(
            f"{BRAND_NAME} is in private alpha right now. Use the email that was "
            f"invited, or ask the {BRAND_NAME} team for access."
        ),
    )


def auth_response(request: Request, payload: dict[str, Any]) -> JSONResponse:
    response = JSONResponse(payload)
    _apply_auth_session_cookies(request, response, payload)
    # Sign-in owns the final session after any browser renewal.
    request.state.renewed_browser_session = None
    return response


def _apply_auth_session_cookies(
    request: Request,
    response: Response,
    payload: dict[str, Any],
) -> None:
    session = payload.get("session")
    if not isinstance(session, dict):
        return

    access_token = session.get("access_token")
    refresh_token = session.get("refresh_token")
    max_age = session.get("expires_in")
    cookie_kwargs: dict[str, Any] = {
        "httponly": True,
        "path": "/",
        **browser_cookie_policy(request),
    }
    if isinstance(max_age, int):
        cookie_kwargs["max_age"] = max_age

    if isinstance(access_token, str) and access_token:
        set_browser_cookie(response, "sb-auth-token", access_token, **cookie_kwargs)
    if isinstance(refresh_token, str) and refresh_token:
        set_browser_cookie(
            response,
            "sb-refresh-token",
            refresh_token,
            **{**cookie_kwargs, "max_age": REFRESH_COOKIE_MAX_AGE},
        )


def browser_cookie_policy(request: Request) -> dict[str, Any]:
    """One owner for how every Argus browser cookie crosses origins.

    `Lax` depends on the API sharing a registrable domain with the app, which
    is what makes these cookies first-party. Move the API off that domain and
    every browser silently stops returning them; the release-contract test
    that pins the two hosts together is the guard against that.
    """

    return {"secure": _session_cookie_secure(request), "samesite": "lax"}


def _session_cookie_secure(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    forwarded_scheme = forwarded_proto.split(",", 1)[0].strip().lower()
    return (
        request.url.scheme == "https"
        or forwarded_scheme == "https"
        or _production_like_environment()
    )


def _production_like_environment() -> bool:
    for name in ("APP_ENV", "ENVIRONMENT", "ARGUS_ENV", "ARGUS_APP_ENV"):
        value = os.getenv(name, "").strip().lower()
        if value in {"production", "prod", "staging"}:
            return True
    return False


def dev_memory_fallback_enabled() -> bool:
    return os.getenv("ARGUS_DEV_MEMORY_FALLBACK", "").strip().lower() == "true"


def request_access_token(request: Request) -> str | None:
    """The bearer token, or the Supabase session cookie's access token."""
    renewed_token = getattr(request.state, "access_token", None)
    if isinstance(renewed_token, str) and renewed_token:
        return renewed_token
    auth_header = request.headers.get("Authorization")
    token = None
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.removeprefix("Bearer ")
    else:
        potential_tokens = []
        for key, value in request.cookies.items():
            if key.startswith("sb-") and ("auth-token" in key or "access-token" in key):
                try:
                    clean_value = value.strip('"')
                    if clean_value.startswith("{") or clean_value.startswith("["):
                        token_data = json.loads(clean_value)
                        extracted = (
                            token_data.get("access_token")
                            if isinstance(token_data, dict)
                            else None
                        )
                        if extracted:
                            potential_tokens.append(extracted)
                    else:
                        potential_tokens.append(clean_value)
                except Exception:
                    potential_tokens.append(value)

        for token_value in potential_tokens:
            if token_value:
                token = token_value
                break

    return token


def mock_auth_enabled() -> bool:
    return (
        os.getenv("NEXT_PUBLIC_MOCK_AUTH", "").strip().lower() == "true"
        or os.getenv("CUADRAO_MOCK_AUTH", "").strip().lower() == "true"
    )


def current_user(request: Request) -> User:
    with timed(request, AUTH):
        return signed_in_user(request, Door.APP)


def signed_in_user(request: Request, door: Door) -> User:
    if mock_auth_enabled():
        if api_state.supabase_gateway is not None:
            try:
                user = api_state.supabase_gateway.get_or_create_mock_user()
                store_account_context(request, registered_account_context(user.id))
                return user
            except Exception:
                if not dev_memory_fallback_enabled():
                    raise
        user = api_state.store.get_or_create_dev_user()
        store_account_context(request, registered_account_context(user.id))
        return user

    gateway = api_state.supabase_gateway
    if gateway is None:
        raise problem(
            request,
            status_code=500,
            code="internal_error",
            title="Internal Error",
            detail="Supabase persistence is required for non-mock authentication.",
        )

    token = request_access_token(request)
    try:
        with timed(request, AUTH_RENEW):
            token = renew_browser_token(request, gateway, token)
    except Exception:
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail="Invalid or expired session.",
        ) from None

    if not token:
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail="Missing or invalid Authorization header or session cookie.",
        )

    identity = _identity(request, gateway, token, door)
    if isinstance(identity, DeletionRequester):
        request.state.account_deletion_started = True
        # Only the id is used: the run already holds everything else it needs.
        now = datetime.now(timezone.utc)
        return User(id=str(identity.user_id), email=None, created_at=now, updated_at=now)

    user = _profile(gateway, identity)
    store_account_context(
        request, registered_account_context(user.id, standing=identity.standing, admin=identity.admin)
    )
    return user


def _profile(gateway: Any, identity: Admitted) -> User:
    if identity.profile is None:
        return gateway.get_or_create_profile_for_auth_user(identity.as_auth_user())
    return apply_profile_repair(
        gateway, User.model_validate(identity.profile), identity.email, identity.admin
    )


def _identity(
    request: Request, gateway: Any, token: str, door: Door
) -> Admitted | DeletionRequester:
    try:
        identity = resolve_identity(
            request, gateway, token, door, AdmissionPolicy.from_settings()
        )
    except AccountFactsUnavailable:
        raise problem(
            request,
            status_code=503,
            code="auth_session_verification_unavailable",
            title="Session Verification Unavailable",
            detail=f"{BRAND_NAME} could not verify this session. Please try again.",
        ) from None
    if isinstance(identity, Refused) and identity.reason == "not_admitted":
        raise private_alpha_access_problem(request)
    if isinstance(identity, Refused):
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail=(
                "A registered account is required."
                if identity.registered_account_required
                else "Invalid or expired access token."
            ),
        )
    return identity


def standing_account(request: Request) -> bool:
    return account_context(request).standing


def require_standing_account(
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
) -> None:
    if not standing_account(request):
        raise private_alpha_access_problem(request)
