from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger

from argus.api import state as api_state
from argus.api.account_access import permanent_account_access_allowed
from argus.api.browser_cookies import delete_browser_cookie
from argus.api.business_spaces import business_access
from argus.api.client_ip import resolve_client_ip
from argus.api.dependencies import (
    auth_response,
    current_user,
    problem,
    request_access_token,
)
from argus.api.rate_limits import SlidingWindowLimiter
from argus.api.schemas import (
    AccessRequestAccepted,
    AccessRequestCreate,
    LoginRequest,
    SignupRequest,
    User,
)
from argus.domain.brand import BRAND_NAME
from argus.domain.existing_account_email import send_existing_account_notice
from argus.domain.login_browser_check import CaptchaVerificationError
from argus.domain.username_signup import serialized_username_signup

router = APIRouter(prefix="/api/v1", tags=["auth"])

AUTH_LOGIN_ATTEMPT_LIMIT = 8
AUTH_SIGNUP_ATTEMPT_LIMIT = 5
AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT = 5
_AUTH_ATTEMPT_WINDOW_SECONDS = 10 * 60
_AuthAction = Literal["login", "signup", "access_request"]
_AUTH_ATTEMPT_LIMITER = SlidingWindowLimiter()


def reset_auth_attempt_limiter_for_tests() -> None:
    _AUTH_ATTEMPT_LIMITER.reset()


def _login_auth_problem(request: Request) -> HTTPException:
    return problem(
        request,
        status_code=401,
        code="unauthorized",
        title="Unauthorized",
        detail="Invalid email or password.",
    )


def _revoke_just_issued_session(result: object) -> None:
    if not isinstance(result, dict):
        return
    session = result.get("session")
    if not isinstance(session, dict):
        return
    token = session.get("access_token")
    if not isinstance(token, str) or not token:
        return
    gateway = api_state.supabase_gateway
    if gateway is None:
        return
    try:
        gateway.client.auth.admin.sign_out(token, scope="local")
    except Exception:
        logger.warning("Denied sign-in left a provider session that could not be revoked")


def _openapi_error_response(description: str) -> dict[str, object]:
    return {
        "description": description,
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/Error"}}
        },
    }


_LOGIN_UNIFORM_FAILURE_OPENAPI = _openapi_error_response(
    "Uniform login failure: private-alpha denial, invalid credentials, "
    "or a failed server-side browser check. No session is created."
)


def _signup_auth_problem(
    request: Request,
    *,
    reason: Literal["access_denied", "username_unavailable", "signup_failed"],
) -> HTTPException:
    logger.warning(
        "Signup rejected: surface={surface} reason={reason} request_id={request_id}",
        surface="direct_signup",
        reason=reason,
        request_id=request.state.request_id,
    )
    return problem(
        request,
        status_code=400,
        code="auth_signup_failed",
        title="Signup Failed",
        detail="Signup failed. Please try again.",
    )


def _enforce_auth_attempt_limit(
    request: Request,
    *,
    action: _AuthAction,
    email: str,
) -> None:
    limits = {
        "login": AUTH_LOGIN_ATTEMPT_LIMIT,
        "signup": AUTH_SIGNUP_ATTEMPT_LIMIT,
        "access_request": AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT,
    }
    limit = limits[action]
    retry_after = _AUTH_ATTEMPT_LIMITER.record_or_retry_after(
        keys=(
            f"{action}:ip:{resolve_client_ip(request)}",
            f"{action}:email:{email.strip().casefold()}",
        ),
        limit=limit,
        window_seconds=_AUTH_ATTEMPT_WINDOW_SECONDS,
    )
    if retry_after is None:
        return
    raise problem(
        request,
        status_code=429,
        code="too_many_requests",
        title="Too Many Requests",
        detail=("Too many authentication attempts. Please wait before trying again."),
        headers={"Retry-After": str(retry_after)},
    )


@router.get("/auth/session")
def auth_session(
    user: User = Depends(current_user),  # noqa: B008
) -> dict[str, object]:
    return {
        "authenticated": True,
        "user": user.model_dump(mode="json"),
    }


@router.post("/auth/signup", openapi_extra={"security": []})
def signup(
    request: Request, body: SignupRequest, background_tasks: BackgroundTasks
) -> JSONResponse:
    if api_state.supabase_gateway is None:
        raise problem(
            request,
            status_code=500,
            code="internal_error",
            title="Internal Error",
            detail="Supabase persistence is required for authentication.",
        )
    _enforce_auth_attempt_limit(request, action="signup", email=body.email)
    if not permanent_account_access_allowed(
        api_state.supabase_gateway, body.email, business_access()
    ):
        raise _signup_auth_problem(request, reason="access_denied")
    try:
        with serialized_username_signup(
            api_state.DATABASE_URL,
            body.email,
            body.username,
        ) as prevalidation:
            if (
                body.username is not None
                and not prevalidation.auth_user_exists
                and not prevalidation.username_available
            ):
                raise _signup_auth_problem(request, reason="username_unavailable")
            result = api_state.supabase_gateway.signup(
                email=body.email,
                password=body.password,
                captcha_token=body.captcha_token,
                display_name=body.display_name,
                username=body.username,
                language=body.language,
                age_confirmed_at=body.age_confirmed_at,
            )
            auth_user = result.get("user")
            if not isinstance(auth_user, dict):
                raise RuntimeError("Provider signup did not return an Auth user.")
            identities = auth_user.get("identities")
            # Supabase uses an empty identity list for its obfuscated existing-user
            # response. Persisting that fake user would reveal the account exists.
            if identities != []:
                profile = api_state.supabase_gateway.get_or_create_profile_for_auth_user(
                    auth_user
                )
                if body.age_confirmed_at is not None:
                    api_state.supabase_gateway.record_age_confirmation(
                        profile.id, body.age_confirmed_at
                    )
            else:
                background_tasks.add_task(
                    send_existing_account_notice,
                    recipient=body.email,
                    language=body.language,
                )
            return auth_response(request, result)
    except HTTPException:
        raise
    except Exception:
        raise _signup_auth_problem(request, reason="signup_failed") from None


@router.post(
    "/auth/access-requests",
    openapi_extra={"security": []},
    response_model=AccessRequestAccepted,
    status_code=202,
)
def request_access(
    request: Request,
    body: AccessRequestCreate,
) -> AccessRequestAccepted:
    _enforce_browser_auth_origin(request)
    _enforce_auth_attempt_limit(
        request,
        action="access_request",
        email=body.email,
    )
    if api_state.supabase_gateway is None:
        raise problem(
            request,
            status_code=503,
            code="access_request_unavailable",
            title="Access Request Unavailable",
            detail=f"{BRAND_NAME} could not record this access request. Please try again.",
        )
    try:
        api_state.supabase_gateway.request_private_alpha_access(
            email=body.email,
            language=body.language,
        )
    except Exception:
        raise problem(
            request,
            status_code=503,
            code="access_request_unavailable",
            title="Access Request Unavailable",
            detail=f"{BRAND_NAME} could not record this access request. Please try again.",
        ) from None
    return AccessRequestAccepted(accepted=True)


@router.post(
    "/auth/login",
    openapi_extra={"security": []},
    responses={401: _LOGIN_UNIFORM_FAILURE_OPENAPI},
)
def login(request: Request, body: LoginRequest) -> JSONResponse:
    _enforce_browser_auth_origin(request)
    if api_state.supabase_gateway is None:
        raise problem(
            request,
            status_code=500,
            code="internal_error",
            title="Internal Error",
            detail="Supabase persistence is required for authentication.",
        )
    _enforce_auth_attempt_limit(request, action="login", email=body.email)
    allowed = permanent_account_access_allowed(
        api_state.supabase_gateway, body.email, business_access()
    )
    try:
        result = api_state.supabase_gateway.login(
            email=body.email,
            password=body.password,
            captcha_token=body.captcha_token,
        )
    except CaptchaVerificationError:
        raise _login_auth_problem(request) from None
    except Exception:
        raise _login_auth_problem(request) from None
    if not allowed:
        _revoke_just_issued_session(result)
        raise _login_auth_problem(request)
    return auth_response(request, result)


def _enforce_browser_auth_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    from argus.api.app_setup import cors_allow_origins

    if origin in cors_allow_origins():
        return
    raise problem(
        request,
        status_code=403,
        code="csrf_origin_rejected",
        title="Request Rejected",
        detail="This authentication request did not come from an allowed origin.",
    )


@router.post("/auth/logout", openapi_extra={"security": []})
def logout(request: Request) -> JSONResponse:
    _enforce_browser_auth_origin(request)
    try:
        gateway = api_state.supabase_gateway
        if gateway is not None:
            authorization = request.headers.get("Authorization")
            if authorization is not None:
                token = (
                    authorization.removeprefix("Bearer ").strip()
                    if authorization.startswith("Bearer ")
                    else None
                )
            else:
                token = request_access_token(request)
                refresh = request.cookies.get("sb-refresh-token")
                if refresh:
                    try:
                        payload = gateway.refresh_browser_session(refresh)
                        token = payload["session"]["access_token"]
                    except Exception:
                        logger.warning(
                            "Logout refresh resolution failed; using access cookie"
                        )
            if token:
                gateway.client.auth.admin.sign_out(token, scope="local")
    except Exception:
        logger.warning("Logout session revocation failed; clearing browser cookies")
    response = JSONResponse({"success": True})
    delete_browser_cookie(response, "sb-auth-token", path="/")
    delete_browser_cookie(response, "sb-refresh-token", path="/")
    return response
