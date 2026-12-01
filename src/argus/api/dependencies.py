from __future__ import annotations

import json
import os
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger

from argus.api import state as api_state
from argus.api.account_access import (
    permanent_account_access_allowed,
    registered_account_context,
    store_account_context,
)
from argus.api.auth_sessions import (
    AuthSessionVerificationUnavailable,
    auth_session_is_active,
)
from argus.api.browser_cookies import set_browser_cookie
from argus.api.browser_session import REFRESH_COOKIE_MAX_AGE, renew_browser_token
from argus.api.schemas import User
from argus.api.server_timing import (
    AUTH,
    AUTH_ALLOWLIST,
    AUTH_PROFILE,
    AUTH_RENEW,
    AUTH_SESSION,
    AUTH_USER,
    timed,
)
from argus.domain.brand import BRAND_NAME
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
                }
                for error in errors
            ]
        },
    }


async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    request_id = (
        getattr(request.state, "request_id", None)
        or request.headers.get("x-request-id")
        or api_state.store.new_id()
    )
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception as error:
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
        response = JSONResponse(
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
    renewed = getattr(request.state, "renewed_browser_session", None)
    if renewed is not None and response.status_code < 400:
        _apply_auth_session_cookies(request, response, renewed)
    response.headers["X-Request-Id"] = request_id
    return response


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
    response: JSONResponse,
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
        return _signed_in_user(request)


def _signed_in_user(request: Request) -> User:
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

    if api_state.supabase_gateway is None:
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
            token = renew_browser_token(request, api_state.supabase_gateway, token)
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

    try:
        with timed(request, AUTH_USER):
            auth_user = api_state.supabase_gateway.get_auth_user_from_token(token)
    except Exception:
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail="Invalid or expired access token.",
        ) from None

    if auth_user.get("is_anonymous") is True:
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail="A registered account is required.",
        )

    auth_user_id = str(auth_user.get("id") or "")
    try:
        # Also false for an account-deletion placeholder (banned with no
        # sessions, so defense in depth) and for a person whose deletion run
        # is in flight: that account is locked until the run finishes. Only
        # POST /account/delete accepts the latter, to resume its own run
        # (argus.api.account_deletion_auth).
        with timed(request, AUTH_SESSION):
            session_is_active = auth_session_is_active(
                database_url=api_state.DATABASE_URL,
                token=token,
                user_id=auth_user_id,
            )
    except AuthSessionVerificationUnavailable:
        raise problem(
            request,
            status_code=503,
            code="auth_session_verification_unavailable",
            title="Session Verification Unavailable",
            detail=f"{BRAND_NAME} could not verify this session. Please try again.",
        ) from None
    if not session_is_active:
        raise problem(
            request,
            status_code=401,
            code="unauthorized",
            title="Unauthorized",
            detail="Invalid or expired access token.",
        )

    from argus.api.business_spaces import business_access

    auth_email = str(auth_user.get("email") or "")
    with timed(request, AUTH_ALLOWLIST):
        allowed = permanent_account_access_allowed(
            api_state.supabase_gateway, auth_email, business_access()
        )
    if not allowed:
        raise private_alpha_access_problem(request)

    with timed(request, AUTH_PROFILE):
        user = api_state.supabase_gateway.get_or_create_profile_for_auth_user(auth_user)
    store_account_context(request, registered_account_context(user.id))
    return user


def standing_account(user: User) -> bool:
    """The caller is admitted by the allowlist or by open sign-up, not only by a
    Business invitation or grant. Only starting a new Business requires standing. True
    while ``CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED`` is off, when a Business
    admits no one and the gate alone decides."""

    from argus.domain.business.config import business_invite_admission_enabled

    if (
        not business_invite_admission_enabled()
        or mock_auth_enabled()
        or api_state.supabase_gateway is None
    ):
        return True
    return permanent_account_access_allowed(
        api_state.supabase_gateway, user.email or "", None
    )


def require_standing_account(
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
) -> None:
    if not standing_account(user):
        raise private_alpha_access_problem(request)
