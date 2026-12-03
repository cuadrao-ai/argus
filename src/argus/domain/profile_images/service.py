"""One photo per person and one logo per Business, served as signed URLs.

The server is the one owner of the picture: every upload is re-encoded to the
one stored shape (``images.square_webp``), written to the bucket, and then
recorded in the subject's row. The row's content hash is the picture's version,
and ``Subject.address`` alone turns it into where the picture is stored. A
reader gets a URL only when the row exists and its object is there.
"""

from __future__ import annotations

import hashlib
from collections import Counter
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
class PhotoAddressBackfill:
    """What one pass over the stored person photos did, as counts."""

    #: Photos copied to the address their row names.
    copied: int
    #: Folders emptied of everything the row does not name.
    cleared: int
    #: Rows with no stored object that hashes to them. Nothing was changed.
    unresolved: int


@dataclass(frozen=True)
class Subject:
    kind: Kind
    id: str

    @property
    def folder(self) -> str:
        return f"{_FOLDERS[self.kind]}/{self.id}/"

    @property
    def versioned(self) -> bool:
        """A person's photo has an address per version, written once. The
        Business logo has one address, replaced in place."""

        return self.kind == "person"

    def address(self, sha256: str) -> str:
        """Where the picture with this content hash is stored."""

        return f"{self.folder}{sha256 if self.versioned else SIZE}.webp"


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
        addresses = {
            subject_id: subjects[subject_id].address(row.sha256)
            for subject_id, row in rows.items()
        }
        signed = self._objects.signed_urls(list(addresses.values()), self._ttl)
        if missing := sum(address not in signed for address in addresses.values()):
            logger.warning("profile_image_object_missing kind={} count={}", kind, missing)
        return {
            subject_id: _picture(
                subjects[subject_id], signed.get(addresses[subject_id]), rows[subject_id]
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
        sha256 = _sha256(stored)
        address = subject.address(sha256)
        # The object, then the row, then what the row stopped naming. A
        # failure in between leaves an object nobody is told about, never a
        # row pointing at nothing, and the next write removes it.
        self._objects.put(address, stored, OUTPUT_MEDIA_TYPE)
        self._store.save(subject.kind, subject.id, sha256)
        self._keep_only(subject, address)

    def remove(
        self,
        subject: Subject,
        *,
        after_commit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        """Row first, so readers stop being told; then its objects. Idempotent."""

        self._store.delete(subject.kind, subject.id)
        if after_commit is None:
            self._keep_only(subject, None)
        else:
            after_commit(lambda: self._keep_only(subject, None))

    def erase(self, subject: Subject) -> None:
        """The folder alone: the row goes with its auth user or its space."""

        self._keep_only(subject, None)
        if subject.kind == "business":
            self._objects.remove_identity(subject.id)

    def backfill_photo_addresses(self) -> PhotoAddressBackfill:
        """Put every person's photo at the address its row names.

        Safe to repeat and to stop at any point. A pass copies each photo
        stored elsewhere in its person's folder, checks the copy, and leaves
        the original, which a server from before versioned addresses still
        reads. Only a pass that found every photo already in place removes
        the rest of each folder; after any other pass that older server may
        still be the one serving. The log line carries counts and no person.
        """

        rows = self._store.all_rows("person")
        copies = Counter(
            self._copy_to_address(person(user_id), row.sha256)
            for user_id, row in rows.items()
        )
        cleared = 0
        if not copies["copied"] and not copies["unresolved"]:
            cleared = sum(
                self._clear_others(person(user_id), row.sha256)
                for user_id, row in rows.items()
            )
        done = PhotoAddressBackfill(copies["copied"], cleared, copies["unresolved"])
        logger.info(
            "profile_photo_addresses_backfilled copied={} cleared={} unresolved={}",
            done.copied,
            done.cleared,
            done.unresolved,
        )
        return done

    def _copy_to_address(self, subject: Subject, sha256: str) -> str:
        address = subject.address(sha256)
        stored = self._objects.files(subject.folder)
        others = [path for path in stored if path != address]
        if address in stored and (not others or self._holds(address, sha256)):
            return "in_place"
        for path in others:
            content = self._objects.read(path)
            if _sha256(content) == sha256:
                self._objects.put(address, content, OUTPUT_MEDIA_TYPE)
                if self._holds(address, sha256):
                    return "copied"
                self._objects.remove(address)
        return "unresolved"

    def _clear_others(self, subject: Subject, sha256: str) -> bool:
        """True when the folder held more than the photo its row names."""

        address = subject.address(sha256)
        stored = self._objects.files(subject.folder)
        if address not in stored or stored == [address]:
            return False
        if not self._holds(address, sha256):
            return False
        row = self._store.get_many(subject.kind, [subject.id]).get(subject.id)
        if row is None or row.sha256 != sha256:
            return False
        self._keep_only(subject, address)
        return True

    def _holds(self, address: str, sha256: str) -> bool:
        return _sha256(self._objects.read(address)) == sha256

    def _keep_only(self, subject: Subject, address: str | None) -> None:
        """Remove every object in the subject's folder but the one at ``address``."""

        for path in self._objects.files(subject.folder):
            if path != address:
                self._objects.remove(path)


def photo_fields(picture: Picture | None) -> PersonPhoto:
    if picture is None:
        return {"photo_url": None, "photo_version": None}
    return {"photo_url": picture.url, "photo_version": picture.version}


def _picture(subject: Subject, url: str | None, row: StoredImage) -> Picture | None:
    if url is None:
        return None
    if not subject.versioned:
        # One address for every version, so the content hash makes a replaced
        # picture a new URL for every cache in between.
        url = f"{url}{'&' if '?' in url else '?'}v={row.sha256[:12]}"
    return Picture(url, row.sha256)


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
