"""Business logos are managed by a live Owner or Admin in the selected Business."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg import Connection

from argus.api.business import (
    BusinessContext,
    manager_only,
    require_business_document_write,
    require_business_management,
)
from argus.api.business_schemas import BusinessSpaceInfo
from argus.api.business_spaces import (
    business_access,
    business_spaces,
    space_missing_problem,
    space_payload,
)
from argus.api.dependencies import problem
from argus.api.documents import DOCUMENT_CONTEXT, NO_STORE, DocumentContext
from argus.api.profile_images import (
    IMAGE_BODY_BYTES,
    PICTURE_UPLOAD_BUSY,
    image_dimension_description,
    image_max_mib,
    image_problem,
    image_upload,
    picture_upload_slot,
    require_profile_images,
    storage_problem,
)
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.postgres_connection import BorrowedConnection
from argus.domain.profile_images import (
    InvalidImage,
    ProfileImageStorageUnavailable,
    business,
)

router = APIRouter()

_RESPONSES = {
    403: {
        "description": "`business_permission_denied`: the live grant does not hold `manage`."
    },
    413: {"description": f"`image_too_large`: the picture is over {image_max_mib()}."},
    415: {"description": "`image_media_type_unsupported`: not a JPEG, PNG, WebP or HEIF."},
    422: {
        "description": f"`image_invalid`: not {image_dimension_description()} (`context.reason`: `undecodable`, `too_small`, `animated`, `too_many_pixels`)."
    },
    503: {
        "description": "`profile_images_unavailable` or `profile_image_storage_unavailable`: pictures cannot be served or saved right now."
    },
}


def _require_manager(request: Request, context: BusinessContext) -> None:
    access = (
        PostgresAccessStore(BorrowedConnection(context.connection))
        if context.connection is not None
        else business_access()
    )
    found = access.granted(context.scope.actor_id, context.scope.grant_id)
    if found is None or "manage" not in found.permissions:
        raise problem(
            request,
            status_code=403,
            code="business_permission_denied",
            title="Forbidden",
            detail="This access does not allow changing the logo.",
            headers=NO_STORE,
        )


def _payload(
    request: Request, space_id: str, connection: Connection | None = None
) -> dict[str, Any]:
    spaces = (
        PostgresSpaceStore(BorrowedConnection(connection))
        if connection is not None
        else business_spaces()
    )
    space = spaces.get(space_id)
    if space is None:
        raise space_missing_problem(request)
    return space_payload(space, connection=connection)


async def _logo_upload_slot(
    request: Request,
    context: DocumentContext = DOCUMENT_CONTEXT,
) -> AsyncIterator[None]:
    with picture_upload_slot(request, context.user_id):
        yield


@router.put(
    "/logo", response_model=BusinessSpaceInfo,
    responses={**_RESPONSES, 429: PICTURE_UPLOAD_BUSY},
    dependencies=[Depends(_logo_upload_slot, scope="function")],
    max_body_size=IMAGE_BODY_BYTES,
    description=f"Replace the Business logo with raw JPEG, PNG, WebP or HEIF bytes (at most {image_max_mib()}). "
    "It is stored as a WebP square with its metadata dropped.",
)
def put_logo(
    request: Request,
    upload: Annotated[tuple[str, bytes] | HTTPException, Depends(image_upload)],
    context: Annotated[BusinessContext, Depends(require_business_document_write)],
) -> dict[str, Any]:
    # The scope was just proved by require_business_document_write, after the body.
    manager_only(request, context)
    images = require_profile_images(request)
    if isinstance(upload, HTTPException):
        raise upload
    media_type, content = upload
    space_id = context.scope.owner.space_id
    try:
        stored = images.convert(content, media_type)
        with contextmanager(require_business_management)(request, context) as guarded:
            if guarded.connection is None:
                _require_manager(request, guarded)
            images = require_profile_images(request, connection=guarded.connection)
            images.store_converted(
                business(space_id), stored, after_commit=guarded.after_commit,
            )
            return _payload(request, space_id, guarded.connection)
    except InvalidImage as error:
        raise image_problem(request, error) from None
    except ProfileImageStorageUnavailable:
        raise storage_problem(request) from None


@router.delete("/logo", status_code=204, responses={k: _RESPONSES[k] for k in (403, 503)})
def delete_logo(
    request: Request,
    context: Annotated[
        BusinessContext, Depends(require_business_management, scope="function")
    ],
) -> Response:
    """Remove the Business logo; removing an absent logo is a 204 too."""

    _require_manager(request, context)
    images = require_profile_images(request, connection=context.connection)

    def after_commit(remove: Callable[[], None]) -> None:
        def cleanup() -> None:
            try:
                remove()
            except ProfileImageStorageUnavailable:
                raise storage_problem(request) from None

        assert context.after_commit is not None
        context.after_commit(cleanup)

    try:
        images.remove(
            business(context.scope.owner.space_id),
            after_commit=after_commit if context.after_commit is not None else None,
        )
    except ProfileImageStorageUnavailable:
        raise storage_problem(request) from None
    return Response(status_code=204, headers=NO_STORE)
