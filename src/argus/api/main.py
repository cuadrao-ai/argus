from __future__ import annotations

import re

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import Field
from pydantic_settings import BaseSettings

from argus.api import app_setup, openapi_compat, pagination, search_utils
from argus.api import state as api_state
from argus.api.body_limits import JSON_BODY_BYTES
from argus.api.business_invite_landing import router as business_invite_landing_router
from argus.api.flat_routes import add_routes
from argus.api.request_access import HEALTH_ROUTE
from argus.api.routers import (
    account,
    auth,
    auth_apple,
    dev,
    feedback,
    financial_accounts,
    internal_client_ip,
    ops,
    personal_invitations,
    profile,
    profile_apple_name,
)

cors_allow_origins = app_setup.cors_allow_origins
app = FastAPI(
    title="Argus Alpha API",
    version="1.0.0-alpha",
    lifespan=app_setup.lifespan,
)
app_setup.add_core_middleware_and_handlers(app)


class DeploymentMetadata(BaseSettings):
    git_sha: str | None = Field(default=None, validation_alias="RENDER_GIT_COMMIT")


@app.get(HEALTH_ROUTE)
def health() -> dict[str, str | None]:
    commit = DeploymentMetadata().git_sha
    return {
        "status": "healthy",
        "version": "1.0.0-alpha",
        "git_sha": commit
        if commit and re.fullmatch(r"[0-9a-fA-F]{40}", commit)
        else None,
    }


API_ROUTERS = (
    auth.router,
    auth_apple.router,
    business_invite_landing_router,
    dev.router,
    profile.router,
    personal_invitations.router,
    profile_apple_name.router,
    financial_accounts.router,
    feedback.router,
    account.router,
    ops.router,
    internal_client_ip.router,
)
for api_router in API_ROUTERS:
    add_routes(app, api_router, max_body_size=JSON_BODY_BYTES)


def _custom_openapi() -> dict:
    if app.openapi_schema:
        return app.openapi_schema
    document = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )
    app.openapi_schema = openapi_compat.customize_openapi_document(document)
    return app.openapi_schema


app.openapi = _custom_openapi  # type: ignore[method-assign]


store = api_state.store
supabase_gateway = api_state.supabase_gateway
_encode_cursor = pagination.encode_cursor
_decode_cursor = pagination.decode_cursor
_search_type_rank = search_utils.search_type_rank
_score_search_item = search_utils.score_search_item
