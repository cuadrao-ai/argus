from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from loguru import logger
from pydantic import ValidationError

from argus.api import state as api_state
from argus.api.account_access import (
    AccountContext,
    account_context,
    personal_invitations_settings,
    public_account_access_enabled,
)
from argus.api.business_guide import dismissed_guide_cards
from argus.api.dependencies import (
    current_user,
    dev_memory_fallback_enabled,
    problem,
)
from argus.api.documents import NO_STORE
from argus.api.profile_images import (
    IMAGE_BODY_BYTES,
    IMAGE_UPLOAD_BODY,
    IMAGE_UPLOAD_REFUSALS,
    PICTURE_UPLOAD_BUSY,
    image_crop,
    image_dimension_description,
    image_max_mib,
    image_problem,
    image_upload,
    picture_upload_slot,
    pictures,
    require_profile_images,
    storage_problem,
)
from argus.api.schemas import (
    AppleIdentity,
    GuideCardId,
    ProfilePatch,
    User,
    UserResponse,
)
from argus.api.whatsapp import whatsapp_settings_available
from argus.domain.apple_sign_in.identity import LinkedAppleIdentity, linked_apple_identity
from argus.domain.identity_pool import identity_pool_for_database_url
from argus.domain.profile_images import (
    InvalidImage,
    ProfileImageStorageUnavailable,
    person,
)
from argus.domain.profile_images import images as image_rules
from argus.domain.profile_images.appearance import PersonAppearanceKind
from argus.domain.profile_images.service import photo_fields
from argus.domain.store import utcnow

router = APIRouter(prefix="/api/v1", tags=["profile"])


def _user_response(
    user: User,
    context: AccountContext,
    apple_identity: LinkedAppleIdentity | None = None,
    guides: list[GuideCardId] | None = None,
) -> UserResponse:
    return UserResponse(
        user=user,
        picture_transport=image_rules.picture_transport(image_rules.SIZE),
        apple_identity=AppleIdentity(subject=apple_identity.subject)
        if apple_identity
        else None,
        **photo_fields(pictures("person", [user.id])[user.id]),
        account_kind=context.kind,
        capabilities=context.capabilities,
        public_account_access_enabled=public_account_access_enabled(),
        personal_invitations_enabled=personal_invitations_settings().enabled,
        dismissed_guide_cards=guides,
        whatsapp_settings=whatsapp_settings_available(user.id),
    )


def _apple_identity(request: Request, user_id: str) -> LinkedAppleIdentity | None:
    mock_auth = any(
        os.getenv(name, "").strip().lower() == "true"
        for name in ("NEXT_PUBLIC_MOCK_AUTH", "CUADRAO_MOCK_AUTH")
    )
    if mock_auth and api_state.supabase_gateway is None and not api_state.DATABASE_URL:
        return None
    try:
        if not api_state.DATABASE_URL:
            raise RuntimeError("identity_storage_unconfigured")
        pool = identity_pool_for_database_url(api_state.DATABASE_URL)
        with pool.connection() as connection:
            return linked_apple_identity(connection, user_id)
    except Exception:
        raise problem(
            request,
            status_code=503,
            code="apple_identity_unavailable",
            title="Identity unavailable",
            detail="Account identity could not be verified. Try again.",
        ) from None


@router.get("/me", response_model=UserResponse)
def get_me(
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
) -> UserResponse:
    return _me(request, user)


def _me(request: Request, user: User) -> UserResponse:
    context = account_context(request)
    identity = _apple_identity(request, user.id)
    guides = dismissed_guide_cards(request, user.id)
    if api_state.supabase_gateway is not None:
        try:
            profile = api_state.supabase_gateway.get_user(user_id=user.id)
            if profile:
                return _user_response(profile, context, identity, guides)
        except Exception as exc:
            if not dev_memory_fallback_enabled():
                raise
            logger.warning(
                "Supabase profile read failed; using dev memory fallback",
                error=str(exc),
                user_id=user.id,
            )
    if api_state.PERSISTENCE_MODE != "supabase":
        user = api_state.store.users.get(user.id, user)
    return _user_response(user, context, identity, guides)


@router.patch("/me", response_model=UserResponse)
def patch_me(
    patch: ProfilePatch,
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
) -> UserResponse:
    context = account_context(request)
    current = (
        api_state.supabase_gateway.get_user(user_id=user.id)
        if api_state.supabase_gateway is not None
        else api_state.store.users.get(user.id, user)
    )
    if current is None:
        current = user

    data = current.model_dump()
    updates = patch.model_dump(exclude_unset=True)
    updated_fields = sorted(updates)
    data.update(updates)
    if "language" in updates:
        # A saved language is a chosen one; the row keeps that fact beside it.
        language_confirmed = {**data["onboarding"], "language_confirmed": True}
        data["onboarding"] = updates["onboarding"] = language_confirmed
    data["updated_at"] = utcnow()
    try:
        updated = User.model_validate(data)
    except ValidationError as exc:
        raise problem(
            request,
            status_code=422,
            code="invalid_profile_patch",
            title="Invalid Profile Patch",
            detail="The profile update could not be applied.",
            context={"errors": exc.errors()},
        ) from exc

    identity = _apple_identity(request, user.id)
    if api_state.supabase_gateway is not None:
        try:
            # A derived field is not a column; the row stores what it derives from.
            updated = api_state.supabase_gateway.update_user(
                user.id,
                {
                    "id": user.id,
                    **updated.model_dump(mode="json", include=set(updates)),
                    "updated_at": updated.updated_at.isoformat(),
                },
            )
        except Exception as exc:
            if not dev_memory_fallback_enabled():
                raise
            logger.warning(
                "Supabase profile patch failed; using dev memory fallback",
                error=str(exc),
                user_id=user.id,
            )
    api_state.store.users[user.id] = updated
    logger.info(
        "Profile updated",
        user_id=user.id,
        fields=updated_fields,
    )
    return _user_response(
        updated, context, identity, dismissed_guide_cards(request, user.id)
    )


def _choose_in_memory(user: User, kind: PersonAppearanceKind) -> None:
    if api_state.PERSISTENCE_MODE != "supabase":
        current = api_state.store.users.get(user.id, user)
        api_state.store.users[user.id] = current.model_copy(update={"appearance_kind": kind})


_PHOTO_RESPONSES = {
    **IMAGE_UPLOAD_REFUSALS,
    422: {"description": f"`image_invalid`: not {image_dimension_description()} (`context.reason`: `undecodable`, `too_small`, `animated`, `too_many_pixels`, `invalid_crop`)."},
    503: {"description": "`profile_images_unavailable` or `profile_image_storage_unavailable`: pictures cannot be served or saved right now."},
}


async def _photo_upload_slot(
    request: Request, user: Annotated[User, Depends(current_user)],
) -> AsyncIterator[None]:
    with picture_upload_slot(request, user.id):
        yield


@router.put(
    "/me/photo", response_model=UserResponse,
    responses={**_PHOTO_RESPONSES, 429: PICTURE_UPLOAD_BUSY},
    dependencies=[Depends(_photo_upload_slot, scope="function")],
    openapi_extra=IMAGE_UPLOAD_BODY, max_body_size=IMAGE_BODY_BYTES,
    description=f"Replace the profile photo with raw picture bytes (at most {image_max_mib()}). "
    f"The server renders a {image_rules.SIZE} px WebP without metadata and returns the GET /me document.",
)
def put_my_photo(
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
    upload: tuple[str, bytes] | HTTPException = Depends(image_upload),  # noqa: B008
    crop: str | None = None,
) -> UserResponse:
    images = require_profile_images(request)
    if isinstance(upload, HTTPException):
        raise upload
    media_type, content = upload
    try:
        images.replace(person(user.id), content, media_type, image_crop(request, crop))
    except InvalidImage as error:
        raise image_problem(request, error) from None
    except ProfileImageStorageUnavailable:
        raise storage_problem(request) from None
    _choose_in_memory(user, "photo")
    return _me(request, user)


@router.delete(
    "/me/photo", status_code=204, responses={503: _PHOTO_RESPONSES[503]}
)
def delete_my_photo(
    request: Request,
    user: User = Depends(current_user),  # noqa: B008
) -> Response:
    """Remove the person's photo; removing an absent photo is a 204 too."""

    images = require_profile_images(request)
    try:
        images.remove(person(user.id))
    except ProfileImageStorageUnavailable:
        raise storage_problem(request) from None
    _choose_in_memory(user, "color")
    return Response(status_code=204, headers=NO_STORE)
