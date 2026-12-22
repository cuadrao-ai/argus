"""The process's profile pictures service, and the picture upload boundary.

Postgres and the private bucket in ``supabase`` persistence, in memory
otherwise. The profile and Business routes read it through
``profile_images``; a read answers with no URL when the service or its
Storage is away, and logs that.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from fastapi import HTTPException, Request
from loguru import logger
from psycopg import Connection
from pydantic import ValidationError

from argus.api import state as api_state
from argus.api.body_limits import body_limit, read_body
from argus.api.dependencies import problem
from argus.api.documents import NO_STORE
from argus.api.rate_limits import InFlightGate
from argus.domain.postgres_connection import BorrowedConnection
from argus.domain.profile_images import (
    InvalidImage,
    ProfileImages,
    ProfileImageStorageUnavailable,
)
from argus.domain.profile_images import images as image_rules
from argus.domain.profile_images.appearance import PersonAppearance, PersonChoice
from argus.domain.profile_images.images import (
    MEDIA_TYPES,
    UNSPECIFIED_TYPES,
    Crop,
)
from argus.domain.profile_images.objects import (
    InMemoryProfileImageObjects,
    SupabaseProfileImageObjects,
)
from argus.domain.profile_images.service import Picture
from argus.domain.profile_images.store import (
    InMemoryProfileImageStore,
    Kind,
    PostgresProfileImageStore,
)


def image_max_mib() -> str:
    return f"{image_rules.MAX_BYTES / 1048576:g} MiB"


def image_dimension_description() -> str:
    return (
        f"one still picture of at least {image_rules.MIN_SIDE} pixels on each side "
        f"and at most {image_rules.MAX_PIXELS / 1_000_000:g} million pixels in all"
    )


IMAGE_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            media: {"schema": {"type": "string", "format": "binary"}}
            for media in (*MEDIA_TYPES, "application/octet-stream")
        },
    }
}
IMAGE_BODY_BYTES = body_limit(image_rules.MAX_BYTES)
IMAGE_UPLOAD_REFUSALS = {
    413: {"description": f"`image_too_large`: the picture is over {image_max_mib()}."},
    415: {"description": "`image_media_type_unsupported`: not a JPEG, PNG, WebP or HEIF."},
}


PICTURE_UPLOAD_BUSY = {
    "description": "`too_many_requests`: one logo or photo upload at a time per person.",
    "headers": {"Retry-After": {"schema": {"type": "integer"}}},
}
_picture_uploads = InFlightGate()


@contextmanager
def picture_upload_slot(request: Request, person_id: str) -> Iterator[None]:
    if not _picture_uploads.take(person_id, limit=1):
        raise problem(
            request,
            status_code=429,
            code="too_many_requests",
            title="Too Many Requests",
            detail="too_many_requests",
            headers={**NO_STORE, "Retry-After": "2"},
        )
    try:
        yield
    finally:
        _picture_uploads.release(person_id)


LEGACY_PHOTO_COPY_SECONDS = 15.0

_images: ProfileImages | None = None


def profile_images(connection: Connection | None = None) -> ProfileImages | None:
    if _images is not None and connection is not None:
        return _images.with_store(
            PostgresProfileImageStore(BorrowedConnection(connection))
        )
    return _images


def configure_profile_images(service: ProfileImages | None) -> None:
    global _images
    _images = service


def _memory_choices(ids: Sequence[str]) -> dict[str, PersonChoice]:
    return {
        user_id: (user.appearance_kind, user.avatar_theme)
        for user_id in ids
        if (user := api_state.store.users.get(user_id)) is not None
    }


def start_profile_images(app: object) -> None:
    if api_state.PERSISTENCE_MODE != "supabase":
        configure_profile_images(
            ProfileImages(InMemoryProfileImageStore(_memory_choices), InMemoryProfileImageObjects())
        )
        return
    pool = getattr(getattr(app, "state", None), "financial_accounts_pool", None)
    gateway = api_state.supabase_gateway
    if pool is None or gateway is None:
        logger.warning(
            "Profile pictures need DATABASE_URL and Supabase; surface stays off"
        )
        configure_profile_images(None)
        return
    images = ProfileImages(
        PostgresProfileImageStore(pool),
        SupabaseProfileImageObjects(gateway.client.storage),
    )
    configure_profile_images(images)
    copy_legacy_photos(images)


def copy_legacy_photos(
    images: ProfileImages, *, seconds: float = LEGACY_PHOTO_COPY_SECONDS
) -> None:
    """One pass of ``ProfileImages.copy_legacy_photos`` before the API serves.

    The start waits at most ``seconds`` and then goes on, whatever the pass
    did: a photo it did not copy has no URL until the next start. A pass still
    running by then finishes the photo it is on and starts no other.
    """

    timed_out = threading.Event()

    def run() -> None:
        try:
            images.copy_legacy_photos(timed_out.is_set)
        except Exception as error:
            # The error's own text can carry a photo's address, which names a person.
            logger.warning("profile_photo_copy_failed error={}", type(error).__name__)

    worker = threading.Thread(target=run, name="legacy-photo-copy", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        timed_out.set()
        logger.warning("profile_photo_copy_timed_out seconds={}", seconds)


def stop_profile_images(app: object) -> None:
    configure_profile_images(None)


def pictures(
    kind: Kind, ids: Sequence[str], *, connection: Connection | None = None
) -> dict[str, Picture | None]:
    """The picture per id, or None: for a subject with no picture, and for
    every subject while the service or its Storage is away."""

    images = profile_images(connection)
    if images is None:
        return dict.fromkeys(ids)
    try:
        return images.pictures(kind, ids)
    except ProfileImageStorageUnavailable as error:
        logger.warning("profile_image_urls_unavailable", kind=kind, error=str(error))
        return dict.fromkeys(ids)


def picture_urls(
    kind: Kind, ids: Sequence[str], *, connection: Connection | None = None
) -> dict[str, str | None]:
    return {
        subject_id: picture.url if picture is not None else None
        for subject_id, picture in pictures(kind, ids, connection=connection).items()
    }


def person_appearances(
    ids: Sequence[str], *, connection: Connection | None = None
) -> dict[str, PersonAppearance]:
    images = profile_images(connection)
    return images.person_appearances(ids) if images is not None else {}


def require_profile_images(
    request: Request, *, connection: Connection | None = None
) -> ProfileImages:
    images = profile_images(connection)
    if images is None:
        raise problem(
            request,
            status_code=503,
            code="profile_images_unavailable",
            title="Service Unavailable",
            detail="Pictures are not available.",
            headers=NO_STORE,
        )
    return images


async def read_image_upload(request: Request) -> tuple[str, bytes]:
    """The media type and bounded raw bytes of a picture upload."""

    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in MEDIA_TYPES and media_type not in UNSPECIFIED_TYPES:
        raise problem(
            request,
            status_code=415,
            code="image_media_type_unsupported",
            title="Unsupported picture",
            detail="Upload a JPEG, PNG, WebP or HEIF picture.",
            headers=NO_STORE,
        )

    def refusal() -> HTTPException:
        return problem(
            request,
            status_code=413,
            code="image_too_large",
            title="Picture too large",
            detail=f"Upload a picture of at most {image_max_mib()}.",
            headers=NO_STORE,
        )

    return media_type, await read_body(request, image_rules.MAX_BYTES, refusal)


async def image_upload(request: Request) -> tuple[str, bytes] | HTTPException:
    """The upload as a dependency, so the route that converts it can be a
    plain function FastAPI runs off the event loop. A refusal is returned for
    the route to raise after the checks that answer before it."""

    try:
        return await read_image_upload(request)
    except HTTPException as error:
        return error


def image_crop(request: Request, raw: str | None) -> Crop:
    try:
        return Crop.model_validate_json(raw) if raw is not None else Crop()
    except ValidationError:
        raise image_problem(request, InvalidImage("invalid_crop")) from None


def image_problem(request: Request, error: InvalidImage) -> HTTPException:
    return problem(
        request,
        status_code=422,
        code="image_invalid",
        title="Unprocessable picture",
        detail=f"The picture could not be read. Upload a still image of at least {image_rules.MIN_SIDE} pixels.",
        context={"reason": error.reason},
        headers=NO_STORE,
    )


def storage_problem(request: Request) -> HTTPException:
    return problem(
        request,
        status_code=503,
        code="profile_image_storage_unavailable",
        title="Service Unavailable",
        detail="Pictures cannot be saved right now. Try again.",
        headers=NO_STORE,
    )
