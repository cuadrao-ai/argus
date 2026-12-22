"""Public read of exactly the live invitation named by a private email link."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, Field, SecretStr, ValidationError
from starlette.requests import ClientDisconnect

from argus.api.body_limits import body_limit, keep_answer, read_body
from argus.api.business_spaces import business_access
from argus.api.client_ip import resolve_client_ip
from argus.api.documents import NO_STORE
from argus.api.rate_limits import SlidingWindowLimiter
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.config import business_invite_admission_enabled
from argus.domain.business.roles import BusinessRole

router = APIRouter(prefix="/api/v1/business", tags=["business"])
_limiter = SlidingWindowLimiter()
WINDOW_SECONDS = 60
REQUESTS_PER_WINDOW = 20
MAX_PROOF_BYTES = 512


class LinkProof(BaseModel):
    invite_id: UUID
    code: SecretStr = Field(min_length=64, max_length=64)


class LiveLanding(BaseModel):
    state: Literal["pending"]
    business_name: str
    inviter_name: str
    role: BusinessRole
    expires_at: datetime


class UnavailableLanding(BaseModel):
    state: Literal["unavailable"] = "unavailable"


_PROOF_BODY = LinkProof.model_json_schema()


def _unavailable(
    request: Request, status_code: int = 200, retry_after: int | None = None
) -> JSONResponse:
    headers = dict(NO_STORE)
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return keep_answer(
        request,
        JSONResponse(
            UnavailableLanding().model_dump(), status_code=status_code, headers=headers
        ),
    )


@router.post(
    "/invitations/landing",
    max_body_size=body_limit(MAX_PROOF_BYTES),
    response_model=LiveLanding | UnavailableLanding,
    responses={
        429: {
            "model": UnavailableLanding,
            "headers": {"Retry-After": {"schema": {"type": "integer"}}},
        },
        503: {
            "model": UnavailableLanding,
            "description": "The invitation data could not be read. No session verification is performed.",
        },
    },
    openapi_extra={
        "security": [],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _PROOF_BODY}},
        },
    },
)
async def invitation_landing(request: Request) -> JSONResponse:
    """Use a bounded body, not the URL, to keep the code out of access logs."""
    retry = _limiter.record_or_retry_after(
        keys=(resolve_client_ip(request),),
        limit=REQUESTS_PER_WINDOW,
        window_seconds=WINDOW_SECONDS,
    )
    if retry is not None:
        return _unavailable(request, 429, retry)
    if not business_invite_admission_enabled():
        return _unavailable(request)
    try:
        body = await read_body(request, MAX_PROOF_BYTES, lambda: HTTPException(413))
        proof = LinkProof.model_validate_json(body)
    except (ClientDisconnect, HTTPException, ValidationError):
        return _unavailable(request)
    code = proof.code.get_secret_value()
    if any(c not in "0123456789abcdef" for c in code):
        return _unavailable(request)
    store = business_access()
    if not isinstance(store, PostgresAccessStore):
        return _unavailable(request)
    try:
        landing = await run_in_threadpool(
            store.invitation_landing, str(proof.invite_id), code
        )
    except DatabaseError:
        return _unavailable(request, 503)
    if landing is None:
        return _unavailable(request)
    return JSONResponse(jsonable_encoder(landing), headers=NO_STORE)
