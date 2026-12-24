from __future__ import annotations

import asyncio
from typing import Any, Literal
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from loguru import logger
from supabase_auth.errors import AuthApiError

from argus.api import state as api_state
from argus.api.access_approval import (
    AccessApprovalView,
    admin_request,
    approve,
    read_approval,
    send_access_request_notice,
)
from argus.api.account_access import (
    permanent_account_access_allowed,
    personal_invitations_settings,
)
from argus.api.browser_cookies import delete_browser_cookie
from argus.api.browser_session import refresh_session
from argus.api.business_spaces import business_access
from argus.api.client_ip import resolve_client_ip
from argus.api.dependencies import (
    auth_response,
    current_user,
    problem,
    request_access_token,
)
from argus.api.documents import NO_STORE
from argus.api.rate_limits import Attempt, SlidingWindowLimiter
from argus.api.schemas import (
    AccessRequestAccepted,
    AccessRequestCreate,
    LoginRequest,
    SignupConfirmationRequest,
    SignupRequest,
    User,
)
from argus.domain.brand import BRAND_NAME
from argus.domain.existing_account_email import send_existing_account_notice
from argus.domain.login_browser_check import BrowserCheckRefused, password_is_read
from argus.domain.signup_confirmation import (
    CONFIRMATION_TIMEOUT_SECONDS,
    SignupConfirmationError,
    complete_signup_confirmation,
    confirmation_unavailable,
    refused_code,
    work_deadline,
)

router = APIRouter(prefix="/api/v1", tags=["auth"])

AUTH_LOGIN_ATTEMPT_LIMIT = 8
AUTH_SIGNUP_ATTEMPT_LIMIT = 5
AUTH_SIGNUP_CONFIRM_ATTEMPT_LIMIT = 8
AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT = 5
_AUTH_ATTEMPT_WINDOW_SECONDS = 10 * 60
_AuthAction = Literal["login", "signup", "signup_confirm", "access_request"]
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


def _signup_answer(request: Request, session: object = None) -> JSONResponse:
    return auth_response(request, {"user": None, "session": session})


def _signup_auth_problem(
    request: Request,
    *,
    reason: Literal["access_denied", "signup_failed"],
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


def _email_key(action: _AuthAction, email: str) -> str:
    return f"{action}:email:{email.strip().casefold()}"


def _enforce_auth_attempt_limit(
    request: Request,
    *,
    action: _AuthAction,
    email: str | None,
) -> Attempt:
    """``None`` counts the try for the address alone."""
    limits = {
        "login": AUTH_LOGIN_ATTEMPT_LIMIT,
        "signup": AUTH_SIGNUP_ATTEMPT_LIMIT,
        "signup_confirm": AUTH_SIGNUP_CONFIRM_ATTEMPT_LIMIT,
        "access_request": AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT,
    }
    limit = limits[action]
    address = f"{action}:ip:{resolve_client_ip(request)}"
    counted = _AUTH_ATTEMPT_LIMITER.record(
        keys=(address,) if email is None else (address, _email_key(action, email)),
        limit=limit,
        window_seconds=_AUTH_ATTEMPT_WINDOW_SECONDS,
    )
    if isinstance(counted, Attempt):
        return counted
    raise problem(
        request,
        status_code=429,
        code="too_many_requests",
        title="Too Many Requests",
        detail=("Too many authentication attempts. Please wait before trying again."),
        headers={"Retry-After": str(counted)},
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
        result = api_state.supabase_gateway.signup(
            email=body.email,
            password=body.password,
            captcha_token=body.captcha_token,
            display_name=body.display_name,
            language=body.language,
            age_confirmed_at=body.age_confirmed_at,
        )
        auth_user = result.get("user")
        if not isinstance(auth_user, dict):
            raise RuntimeError("Provider signup did not return an Auth user.")
        identities = auth_user.get("identities")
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
        return _signup_answer(request, result.get("session"))
    except AuthApiError as error:
        if error.code == "over_email_send_rate_limit":
            logger.warning(
                "Signup confirmation email refused: surface={surface} reason={reason} request_id={request_id}",
                surface="direct_signup",
                reason=error.code,
                request_id=request.state.request_id,
            )
            return _signup_answer(request)
        raise _signup_auth_problem(request, reason="signup_failed") from None
    except HTTPException:
        raise
    except Exception:
        raise _signup_auth_problem(request, reason="signup_failed") from None


@router.post(
    "/auth/signup/confirm",
    openapi_extra={"security": []},
    responses={
        400: _openapi_error_response("Confirmation refused."),
        429: _openapi_error_response("Too many authentication attempts."),
        503: _openapi_error_response("Confirmation temporarily unavailable."),
    },
)
async def confirm_signup(request: Request, body: SignupConfirmationRequest) -> JSONResponse:
    _enforce_browser_auth_origin(request)
    _enforce_auth_attempt_limit(request, action="signup_confirm", email=body.email)
    gateway = api_state.supabase_gateway
    deadline = asyncio.get_running_loop().time() + CONFIRMATION_TIMEOUT_SECONDS

    async def confirm() -> dict[str, Any]:
        if gateway is None:
            raise confirmation_unavailable()
        try:
            async with asyncio.timeout_at(work_deadline(deadline)):
                allowed = await to_thread.run_sync(
                    lambda: permanent_account_access_allowed(
                        gateway, body.email, business_access()
                    ),
                    abandon_on_cancel=True,
                )
        except Exception:
            raise confirmation_unavailable() from None
        if not allowed:
            raise refused_code()
        try:
            return await complete_signup_confirmation(
                gateway, email=body.email, code=body.code,
                password=body.password, deadline=deadline,
            )
        except SignupConfirmationError:
            raise
        except Exception:
            raise confirmation_unavailable() from None

    try:
        return auth_response(request, await confirm())
    except SignupConfirmationError as error:
        if error.status == 429:
            raise problem(
                request, status_code=429, code="too_many_requests",
                title="Too Many Requests",
                detail="Too many authentication attempts. Please wait before trying again.",
                headers={"Retry-After": error.retry_after} if error.retry_after else None,
            ) from None
        raise problem(
            request, status_code=error.status, code=error.code,
            title="Signup Failed", detail="Signup failed. Please try again.",
        ) from None


@router.post(
    "/auth/access-requests",
    openapi_extra={"security": []},
    response_model=AccessRequestAccepted,
    status_code=202,
)
def request_access(
    request: Request,
    body: AccessRequestCreate,
    background_tasks: BackgroundTasks,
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
        invitations_enabled = personal_invitations_settings().enabled
        credit = {}
        if invitations_enabled and body.invitation_code:
            try:
                credit["invitation_code"] = str(UUID(body.invitation_code))
            except ValueError:
                pass
        request_id = api_state.supabase_gateway.request_private_alpha_access(
            email=body.email, language=body.language, notice=invitations_enabled, **credit,
        )
    except Exception:
        raise problem(
            request,
            status_code=503,
            code="access_request_unavailable",
            title="Access Request Unavailable",
            detail=f"{BRAND_NAME} could not record this access request. Please try again.",
        ) from None
    if request_id:
        background_tasks.add_task(
            send_access_request_notice, api_state.supabase_gateway, request_id
        )
    return AccessRequestAccepted(accepted=True)


_ACCESS_APPROVAL_ERRORS = {
    401: _openapi_error_response("Sign-in is required."),
    403: _openapi_error_response("Admin access is required."),
    404: _openapi_error_response("Access approval is unavailable or the request does not exist."),
}


@router.get(
    "/auth/access-requests/{request_id}",
    response_model=AccessApprovalView,
    responses=_ACCESS_APPROVAL_ERRORS,
)
def access_approval(request: Request, response: Response, request_id: str) -> AccessApprovalView:
    gateway, canonical = admin_request(request, request_id)
    response.headers.update(NO_STORE)
    return read_approval(gateway, canonical)


@router.post(
    "/auth/access-requests/{request_id}/approve",
    response_model=AccessApprovalView,
    responses=_ACCESS_APPROVAL_ERRORS,
)
def approve_access(request: Request, response: Response, request_id: str) -> AccessApprovalView:
    gateway, canonical = admin_request(request, request_id)
    _enforce_browser_auth_origin(request)
    response.headers.update(NO_STORE)
    return approve(gateway, canonical)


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
    is_read = password_is_read(body.password)
    attempt = _enforce_auth_attempt_limit(
        request, action="login", email=body.email if is_read else None
    )
    if not is_read:
        raise _login_auth_problem(request)
    allowed = permanent_account_access_allowed(
        api_state.supabase_gateway, body.email, business_access()
    )
    try:
        result = api_state.supabase_gateway.login(
            email=body.email,
            password=body.password,
            captcha_token=body.captcha_token,
        )
    except BrowserCheckRefused:
        _AUTH_ATTEMPT_LIMITER.give_back(attempt, _email_key("login", body.email))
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
                        payload = refresh_session(gateway, refresh)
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
