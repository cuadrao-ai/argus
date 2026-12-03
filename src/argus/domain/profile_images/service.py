"""One photo per person and one logo per Business, served as signed URLs.

The server is the one owner of the picture: every upload is re-encoded to the
one stored shape (``images.square_webp``), written to the bucket, and then
recorded in the subject's row. A reader gets a URL only when the row exists.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from loguru import logger

from argus.domain.profile_images.appearance import PersonAppearance, PersonPhoto
from argus.domain.profile_images.images import (
    CENTERED_FILL,
    OUTPUT_MEDIA_TYPE,
    SIZE,
    Crop,
    square_webp,
)
from argus.domain.profile_images.objects import (
    ProfileImageObjects,
    ProfileImageStorageUnavailable,
)
from argus.domain.profile_images.store import Kind, ProfileImageStore, StoredImage

URL_TTL_SECONDS = 3600
_FOLDERS: dict[Kind, str] = {"person": "people", "business": "business"}


@dataclass(frozen=True)
class Picture:
    """Where to download a picture now, and what names its content for good."""

    #: Signed, so it differs on every read and expires.
    url: str
    #: The stored content hash: the same for as long as the picture is.
    version: str


@dataclass(frozen=True)
class Subject:
    kind: Kind
    id: str

    @property
    def path(self) -> str:
        return f"{_FOLDERS[self.kind]}/{self.id}/{SIZE}.webp"


def person(user_id: str) -> Subject:
    return Subject("person", user_id)


def business(space_id: str) -> Subject:
    return Subject("business", space_id)


class ProfileImages:
    def __init__(
        self,
        store: ProfileImageStore,
        objects: ProfileImageObjects,
        *,
        url_ttl_seconds: int = URL_TTL_SECONDS,
    ) -> None:
        self._store = store
        self._objects = objects
        self._ttl = url_ttl_seconds

    def with_store(self, store: ProfileImageStore) -> ProfileImages:
        return ProfileImages(store, self._objects, url_ttl_seconds=self._ttl)

    @property
    def objects(self) -> ProfileImageObjects:
        return self._objects

    def pictures(self, kind: Kind, ids: Sequence[str]) -> dict[str, Picture | None]:
        """The picture per id, or None for a subject with none that can be served."""

        rows = self._store.get_many(kind, ids)
        subjects = {subject_id: Subject(kind, subject_id) for subject_id in rows}
        signed = self._objects.signed_urls(
            [subject.path for subject in subjects.values()], self._ttl
        )
        return {
            subject_id: _picture(
                signed.get(subjects[subject_id].path), rows[subject_id]
            )
            if subject_id in rows
            else None
            for subject_id in ids
        }

    def person_appearances(self, ids: Sequence[str]) -> dict[str, PersonAppearance]:
        choices = self._store.person_choices(ids)
        selected = [user_id for user_id, (kind, _) in choices.items() if kind == "photo"]
        try:
            photos = self.pictures("person", selected) if selected else {}
        except ProfileImageStorageUnavailable as error:
            logger.warning("profile_image_urls_unavailable", kind="person", error=str(error))
            photos = {}
        return {
            user_id: {"avatar_theme": theme, **photo_fields(photos.get(user_id))}
            for user_id, (_, theme) in choices.items()
        }

    def url(self, subject: Subject) -> str | None:
        picture = self.pictures(subject.kind, [subject.id])[subject.id]
        return picture.url if picture is not None else None

    def replace(
        self, subject: Subject, content: bytes, media_type: str, crop: Crop = CENTERED_FILL
    ) -> None:
        """Store ``content`` as the subject's picture. Raises ``InvalidImage``."""

        stored = square_webp(content, media_type, crop)
        # The object first, then the row: a crash leaves an object nobody is
        # told about, never a row pointing at nothing.
        self._objects.put(subject.path, stored, OUTPUT_MEDIA_TYPE)
        self._store.save(subject.kind, subject.id, hashlib.sha256(stored).hexdigest())

    def remove(
        self,
        subject: Subject,
        *,
        after_commit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        """Row first, so readers stop being told; then the object. Idempotent."""

        self._store.delete(subject.kind, subject.id)
        if after_commit is None:
            self._objects.remove(subject.path)
        else:
            after_commit(lambda: self._objects.remove(subject.path))

    def erase(self, subject: Subject) -> None:
        """The object alone: the row goes with its auth user or its space."""

        self._objects.remove(subject.path)
        if subject.kind == "business":
            self._objects.remove_identity(subject.id)


def photo_fields(picture: Picture | None) -> PersonPhoto:
    if picture is None:
        return {"photo_url": None, "photo_version": None}
    return {"photo_url": picture.url, "photo_version": picture.version}


def _picture(url: str | None, row: StoredImage) -> Picture | None:
    # The path never changes, so the content hash makes a replaced picture a
    # new URL for every cache in between.
    if url is None:
        return None
    return Picture(
        f"{url}{'&' if '?' in url else '?'}v={row.sha256[:12]}", row.sha256
    )
