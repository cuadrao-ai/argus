from __future__ import annotations

import asyncio
import hmac
import json
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import ValidationError

from argus.api import state as api_state
from argus.api.account_access import permanent_account_access_allowed
from argus.api.business_spaces import business_access
from argus.api.ops_contract import REQUESTED_SIGNUP_DENIAL_PATH
from argus.api.schemas import RequestedSignupDenialRequest

router = APIRouter(tags=["ops"])


def _ops_token() -> str:
    return (os.getenv("CUADRAO_OPS_TOKEN") or "").strip()


def _latin1_bytes(value: str) -> bytes | None:
    try:
        return value.encode("latin-1")
    except UnicodeEncodeError:
        return None


def _require_ops_token(authorization: str | None) -> None:
    expected = _ops_token()
    if not expected:
        raise HTTPException(status_code=404, detail="Not found")
    expected_header = _latin1_bytes(f"Bearer {expected}")
    provided = _latin1_bytes(authorization or "")
    if expected_header is None or provided is None:
        raise HTTPException(status_code=404, detail="Not found")
    if not hmac.compare_digest(provided, expected_header):
        raise HTTPException(status_code=404, detail="Not found")


def _require_ops_authorization(
    authorization: str | None = Header(default=None),
) -> None:
    _require_ops_token(authorization)


def _check(name: str, status: str, duration_ms: int, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "status": status,
        "duration_ms": duration_ms,
        **extra,
    }


async def run_readiness_checks(request: Request, *, force: bool) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    started = time.perf_counter()
    if api_state.supabase_gateway is None:
        checks.append(_check("supabase", "degraded", 0, reason="gateway_unavailable"))
    else:
        try:
            result = await asyncio.to_thread(api_state.supabase_gateway.health_check)
            checks.append(_check("supabase", result["status"], result["duration_ms"]))
        except Exception:
            checks.append(
                _check(
                    "supabase",
                    "degraded",
                    int((time.perf_counter() - started) * 1000),
                )
            )

    del force

    invite_codes = _invite_code_check()
    if invite_codes is not None:
        checks.append(invite_codes)

    status = (
        "ready" if all(check["status"] == "ready" for check in checks) else "degraded"
    )
    return {"status": status, "checks": checks}


def _invite_code_check() -> dict[str, Any] | None:
    """With a code surface on, a missing or short secret makes readiness fail."""
    from argus.domain.business.beta_invites.invite_codes import (
        code_secret_problem,
        code_surface_on,
    )

    if not code_surface_on():
        return None
    if code_secret_problem() is None:
        return _check("invite_codes", "ready", 0)
    return _check("invite_codes", "degraded", 0, reason="invite_code_secret_unusable")


@router.get("/internal/readiness")
async def readiness(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    force: bool = False,
) -> dict[str, Any]:
    _require_ops_token(authorization)
    payload = await run_readiness_checks(request, force=force)
    if payload.get("status") != "ready":
        response.status_code = 503
    return payload


@router.post(
    REQUESTED_SIGNUP_DENIAL_PATH,
    dependencies=[Depends(_require_ops_authorization)],
)
async def requested_signup_denial(request: Request) -> dict[str, bool]:
    try:
        body = RequestedSignupDenialRequest.model_validate(await request.json())
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError):
        raise HTTPException(status_code=422, detail="Invalid request body.") from None
    if api_state.supabase_gateway is None:
        raise HTTPException(status_code=503, detail="Canary probe is unavailable.")
    return {
        "denied": not permanent_account_access_allowed(
            api_state.supabase_gateway, body.email, business_access()
        )
    }
