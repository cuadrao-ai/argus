"""Complete the password write before releasing a signup session."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from uuid import UUID

import httpx
from loguru import logger
from supabase_auth.types import AuthResponse, Session

if TYPE_CHECKING:
    from argus.domain.supabase_gateway import SupabaseGateway

CONFIRMATION_TIMEOUT_SECONDS = 35.0
_CLEANUP_RESERVE_SECONDS = 3.0


class SignupConfirmationError(Exception):
    def __init__(self, status: int, code: str, retry_after: str | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.retry_after = retry_after


def refused_code() -> SignupConfirmationError:
    return SignupConfirmationError(400, "otp_expired")


def confirmation_unavailable() -> SignupConfirmationError:
    return SignupConfirmationError(503, "otp_transient")


def work_deadline(deadline: float) -> float:
    return deadline - _CLEANUP_RESERVE_SECONDS


def _check_verification(response: httpx.Response) -> None:
    if response.is_success:
        return
    if response.status_code == 429:
        delay = response.headers.get("Retry-After")
        raise SignupConfirmationError(
            429, "too_many_requests", delay if delay and delay.isascii() and delay.isdecimal() else None
        )
    if 400 <= response.status_code < 500:
        raise refused_code()
    raise confirmation_unavailable()


async def _save_password(
    admin: httpx.AsyncClient, user_id: str, password: str
) -> None:
    for attempt in range(2):
        try:
            response = await admin.put(
                f"admin/users/{user_id}", json={"password": password}
            )
        except httpx.RequestError:
            if attempt == 0:
                continue
            raise confirmation_unavailable() from None
        if response.is_success:
            return
        if attempt == 0 and response.status_code >= 500:
            continue
        raise confirmation_unavailable()


async def _end_verified_session(
    public: httpx.AsyncClient, token: str, user_id: str, deadline: float
) -> None:
    logger.error("Signup password write failed: user_id={user_id}", user_id=user_id)
    try:
        async with asyncio.timeout_at(deadline):
            await public.post(
                "logout", params={"scope": "local"},
                headers={"Authorization": f"Bearer {token}"},
            )
    except (TimeoutError, httpx.RequestError):
        # The failed write has already been recorded, without any credentials.
        pass


async def complete_signup_confirmation(
    gateway: SupabaseGateway,
    *,
    email: str,
    code: str,
    password: str,
    deadline: float,
) -> dict[str, Any]:
    user_id: str | None = None
    verified_token: str | None = None
    saved = False
    async with (
        gateway.signup_confirmation_client(privileged=False) as public,
        gateway.signup_confirmation_client(privileged=True) as admin,
    ):
        try:
            async with asyncio.timeout_at(work_deadline(deadline)):
                verified = await public.post(
                    "verify", json={"email": email, "token": code, "type": "signup"}
                )
                _check_verification(verified)
                payload = verified.json()
                user_id = str(UUID(payload["user"]["id"]))
                token = payload["access_token"]
                if not isinstance(token, str) or not token:
                    raise confirmation_unavailable()
                verified_token = token
                if payload["user"]["email"].strip().casefold() != email.strip().casefold():
                    raise confirmation_unavailable()
                await _save_password(admin, user_id, password)
                saved = True
                signed_in = await admin.post(
                    "token", params={"grant_type": "password"},
                    json={"email": email, "password": password},
                )
                if not signed_in.is_success:
                    raise confirmation_unavailable()
                session = Session.model_validate(signed_in.json())
                if (
                    str(session.user.id) != user_id
                    or not session.access_token or not session.refresh_token
                    or session.expires_in <= 0
                ):
                    raise confirmation_unavailable()
                return AuthResponse(user=session.user, session=session).model_dump(mode="json")
        except asyncio.CancelledError:
            if user_id and verified_token and not saved:
                await _end_verified_session(public, verified_token, user_id, deadline)
            raise
        except SignupConfirmationError:
            if user_id and verified_token and not saved:
                await _end_verified_session(public, verified_token, user_id, deadline)
            raise
        except (TimeoutError, httpx.RequestError, ValueError, KeyError, TypeError, AttributeError):
            if user_id and verified_token and not saved:
                await _end_verified_session(public, verified_token, user_id, deadline)
            raise confirmation_unavailable() from None
