"""Upload immutable Business identity assets and project temporary image URLs."""

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from argus.api.business import BusinessPerson, chosen_scope, require_business_person
from argus.api.business_spaces import business_access
from argus.api.dependencies import problem
from argus.api.documents import NO_STORE
from argus.api.profile_images import (
    IMAGE_BODY_BYTES,
    IMAGE_UPLOAD_BODY,
    IMAGE_UPLOAD_REFUSALS,
    PICTURE_UPLOAD_BUSY,
    image_crop,
    image_problem,
    image_upload,
    picture_upload_slot,
    require_profile_images,
    storage_problem,
)
from argus.domain.business import workspace_images as image_rules
from argus.domain.business.authority import ActionError
from argus.domain.business.lifecycle import BusinessLifecycleError
from argus.domain.business.locations import LocationDirectory
from argus.domain.business.memberships import MembershipError
from argus.domain.business.space_name import GivenName
from argus.domain.business.workspace import (
    SaveWorkspace,
    WorkspaceError,
    WorkspaceSnapshot,
)
from argus.domain.business.workspace_images import (
    ImageAppearance,
    WorkspaceAsset,
)
from argus.domain.profile_images.images import (
    InvalidImage,
    PictureTransport,
    picture_transport,
)
from argus.domain.profile_images.objects import ProfileImageStorageUnavailable

router = APIRouter()


def workspace_image_problem(request: Request, error: InvalidImage) -> HTTPException:
    return problem(
        request,
        status_code=422,
        code="image_invalid",
        title="Unprocessable picture",
        detail="The Business picture could not be read.",
        context={"reason": error.reason},
        headers=NO_STORE,
    )


class WorkspaceImageLinks(BaseModel):
    asset_id: str
    width: int
    height: int
    source_url: str | None = None
    rendered_url: str | None = None
    rendered_version: str | None = Field(
        default=None,
        description="Names the picture `rendered_url` downloads: it changes only when the source or its crop does, never with the signature. Null exactly when `rendered_url` is.",
    )


class BusinessProfile(WorkspaceSnapshot):
    name: GivenName
    image: WorkspaceImageLinks | None = None
    location_directory: LocationDirectory | None = None
    picture_transport: PictureTransport = Field(description="Recommended long edge for preparing a Business picture before upload.")


def _links(
    request: Request,
    asset: WorkspaceAsset,
    appearance: ImageAppearance | None = None,
    *,
    include_source: bool = True,
) -> WorkspaceImageLinks:
    images = require_profile_images(request)
    paths = [asset.source_path] if include_source else []
    crop = appearance.crop if appearance is not None else None
    render_path = asset.render_path(crop) if crop is not None else None
    if render_path is not None:
        paths.append(render_path)
    urls = images.objects.signed_urls(paths, 3600)
    if any(not urls.get(path) for path in paths):
        raise ProfileImageStorageUnavailable("image_url_unavailable")
    return WorkspaceImageLinks(
        asset_id=asset.id,
        width=asset.width,
        height=asset.height,
        source_url=urls.get(asset.source_path),
        rendered_url=urls.get(render_path) if render_path is not None else None,
        rendered_version=asset.render_version(crop) if crop is not None else None,
    )


def profile_response(
    request: Request, person: BusinessPerson, snapshot: WorkspaceSnapshot
) -> BusinessProfile:
    image = None
    if isinstance(snapshot.appearance, ImageAppearance):
        asset = person.spaces.workspace_asset(
            person.person_id, snapshot.space_id, snapshot.appearance.asset_id
        )
        selected = chosen_scope(request, person.person_id)
        if selected is not None:
            permissions = selected.permissions
        else:
            access = business_access()
            grant = (
                next(
                    (
                        entry
                        for entry in access.spaces_for(person.person_id)
                        if entry.space_id == snapshot.space_id
                    ),
                    None,
                )
                if access is not None
                else None
            )
            if grant is None:
                raise WorkspaceError("business_record_not_found")
            permissions = grant.permissions
        image = _links(
            request, asset, snapshot.appearance, include_source="download" in permissions
        )
    directory = person.spaces.dominican_locations() if snapshot.country == "DO" else None
    return BusinessProfile(
        **snapshot.model_dump(), image=image, location_directory=directory,
        picture_transport=picture_transport(image_rules.SOURCE_EDGE),
    )


async def _identity_upload_slot(
    request: Request,
    person: Annotated[BusinessPerson, Depends(require_business_person)],
) -> AsyncIterator[None]:
    with picture_upload_slot(request, person.person_id):
        yield


@router.post(
    "/spaces/{space_id}/appearance/assets",
    response_model=BusinessProfile | WorkspaceImageLinks,
    responses={
        **IMAGE_UPLOAD_REFUSALS,
        409: {"description": "`business_workspace_stale`: the revision has changed."},
        429: PICTURE_UPLOAD_BUSY,
    },
    dependencies=[Depends(_identity_upload_slot, scope="function")],
    openapi_extra=IMAGE_UPLOAD_BODY,
    max_body_size=IMAGE_BODY_BYTES,
)
def upload_business_identity(
    request: Request,
    response: Response,
    space_id: UUID,
    person: Annotated[BusinessPerson, Depends(require_business_person)],
    upload: Annotated[tuple[str, bytes] | HTTPException, Depends(image_upload)],
    key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    crop: str | None = None,
    expected_revision: Annotated[int | None, Query(ge=0)] = None,
) -> BusinessProfile | WorkspaceImageLinks:
    from argus.api.business_workspace import _failure, _selected

    _selected(request, person, space_id)
    response.headers.update(NO_STORE)
    if (crop is None) != (expected_revision is None):
        raise image_problem(request, InvalidImage("invalid_crop"))
    recipe = image_crop(request, crop)
    if isinstance(upload, HTTPException):
        raise upload
    media_type, content = upload
    images = require_profile_images(request)
    try:
        asset = person.spaces.upload_workspace_image(
            person.person_id,
            str(space_id),
            content,
            media_type,
            key or "",
            images.objects,
        )
        if expected_revision is None:
            return _links(request, asset)
        snapshot = person.spaces.save_workspace(
            person.person_id,
            str(space_id),
            SaveWorkspace(
                expected_revision=expected_revision,
                appearance=ImageAppearance(kind="image", asset_id=asset.id, crop=recipe),
            ),
            key or "",
            images.objects,
        )
        return profile_response(request, person, snapshot)
    except InvalidImage as error:
        raise workspace_image_problem(request, error) from None
    except ProfileImageStorageUnavailable:
        raise storage_problem(request) from None
    except (
        WorkspaceError,
        MembershipError,
        BusinessLifecycleError,
        ActionError,
    ) as error:
        raise _failure(request, error) from None
