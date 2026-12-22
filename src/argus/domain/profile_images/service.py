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
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import repeat
from typing import Literal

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
#: How many photos ``copy_legacy_photos`` asks the bucket about in one call.
LEGACY_PHOTO_BATCH = 50
_FOLDERS: dict[Kind, str] = {"person": "people", "business": "business"}


@dataclass(frozen=True)
class Picture:
    """Where to download a picture now, and what names its content for good."""

    #: Signed, so it differs on every read and expires.
    url: str
    #: The stored content hash: the same for as long as the picture is.
    version: str


@dataclass(frozen=True)
class LegacyPhotoCopy:
    """What one pass over the stored person photos did, as counts."""

    #: Photos copied from the earlier fixed address to the one their row names.
    copied: int
    #: Rows with no object at either address.
    missing: int
    #: Rows whose object at the earlier address is another photo.
    mismatched: int
    #: Rows the pass was stopped before it looked at, each alone or in its batch.
    unreached: int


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


def _legacy_photo_address(subject: Subject) -> str:
    """Where a person's photo was stored before each version had an address."""

    return f"{subject.folder}{SIZE}.webp"


class ProfileImages:
    def __init__(
        self,
        store: ProfileImageStore,
        objects: ProfileImageObjects,
        *,
        url_ttl_seconds: int = URL_TTL_SECONDS,
        committed: ProfileImageStore | None = None,
    ) -> None:
        self._store = store
        #: Opens its own transactions, so it reads what is committed. It is
        #: ``store`` unless ``store`` was lent a caller's transaction.
        self._committed = committed or store
        self._objects = objects
        self._ttl = url_ttl_seconds

    def with_store(self, store: ProfileImageStore) -> ProfileImages:
        return ProfileImages(
            store, self._objects, url_ttl_seconds=self._ttl, committed=self._committed
        )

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

        self.store_converted(subject, self.convert(content, media_type, crop))

    def convert(
        self, content: bytes, media_type: str, crop: Crop = CENTERED_FILL
    ) -> bytes:
        return square_webp(content, media_type, crop)

    def store_converted(
        self,
        subject: Subject,
        stored: bytes,
        *,
        after_commit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        """Store the converted bytes, sweeping only after the row commits."""
        sha256 = _sha256(stored)
        # The object, then the row, then what the row stopped naming. A
        # failure in between leaves an object nobody is told about, never a
        # row pointing at nothing, and the next write removes it.
        with self._store.locked(subject.kind, subject.id) as rows:
            self._objects.put(subject.address(sha256), stored, OUTPUT_MEDIA_TYPE)
            rows.save(subject.kind, subject.id, sha256)
        if after_commit is None:
            self._sweep(subject, self._store)
        else:
            after_commit(lambda: self._sweep(subject, self._committed))

    def remove(
        self,
        subject: Subject,
        *,
        after_commit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        """Row first, so readers stop being told; then its objects. Idempotent."""

        self._store.delete(subject.kind, subject.id)
        if after_commit is None:
            self._sweep(subject, self._store)
        else:
            after_commit(lambda: self._sweep(subject, self._committed))

    def erase(self, subject: Subject) -> None:
        """The folder alone: the row goes with its auth user or its space.

        It takes its turn with the writers, so an object one of them was
        storing when the erase began is in the folder by the time it lists it.
        """

        with self._store.locked(subject.kind, subject.id):
            for path in self._objects.files(subject.folder):
                self._objects.remove(path)
            if subject.kind == "business":
                self._objects.remove_identity(subject.id)

    def copy_legacy_photos(
        self, stopped: Callable[[], bool] = lambda: False
    ) -> LegacyPhotoCopy:
        """Copy each person photo stored at the earlier fixed address to the
        address its row names, which is the only one readers sign.

        The pass removes nothing: a server from before versioned addresses
        still reads the original. It is safe to repeat and to stop at any
        point. A row with nothing to copy is counted and skipped. A row that
        was removed or replaced after the pass listed it is skipped. The log
        line carries counts and no person.

        The rows go oldest first, ``LEGACY_PHOTO_BATCH`` at a time, and a
        batch is copied before the next is asked about. The photos at the
        earlier address are the oldest, so a pass that runs out of time has
        spent it on them. The next pass gets past each finished batch in one
        call, and past each photo no pass can copy in a few.
        """

        rows = self._store.all_rows("person")
        oldest_first = sorted(rows, key=lambda user_id: (rows[user_id].updated_at, user_id))
        outcomes: Counter[str] = Counter()
        for start in range(0, len(oldest_first), LEGACY_PHOTO_BATCH):
            batch = [
                (person(user_id), rows[user_id].sha256)
                for user_id in oldest_first[start : start + LEGACY_PHOTO_BATCH]
            ]
            outcomes.update(self._copy_unstored(batch, stopped))
        done = LegacyPhotoCopy(
            outcomes["copied"],
            outcomes["missing"],
            outcomes["mismatched"],
            outcomes["unreached"],
        )
        skipped = done.missing or done.mismatched or done.unreached
        (logger.warning if skipped else logger.info)(
            "profile_photo_copy copied={} missing={} mismatched={} unreached={}",
            done.copied,
            done.missing,
            done.mismatched,
            done.unreached,
        )
        return done

    def _copy_unstored(
        self, batch: list[tuple[Subject, str]], stopped: Callable[[], bool]
    ) -> Iterator[str]:
        """Copy the photos of ``batch`` not yet at their address, oldest first.

        One call clears a batch that is in place. One that is not is halved
        until each half is in place or one photo, so a photo no pass can copy
        costs a few calls and not the batch around it.
        """

        if stopped():
            yield from repeat("unreached", len(batch))
        elif len(batch) == 1:
            yield self._copy_legacy_photo(*batch[0])
        elif not self._objects.all_stored(
            [subject.address(sha256) for subject, sha256 in batch]
        ):
            half = len(batch) // 2
            yield from self._copy_unstored(batch[:half], stopped)
            yield from self._copy_unstored(batch[half:], stopped)

    def _copy_legacy_photo(
        self, subject: Subject, sha256: str
    ) -> Literal["in_place", "copied", "missing", "mismatched", "row_changed"]:
        """One photo, in its person's turn. An erase or a cleanup that ran
        first left nothing at the earlier address to copy, and one that runs
        after finds the copy in the folder."""

        with self._store.locked(subject.kind, subject.id) as rows:
            row = rows.get_many(subject.kind, [subject.id]).get(subject.id)
            if row is None or row.sha256 != sha256:
                # Removed or replaced since the pass listed it, and a replace
                # stores its photo at the versioned address itself.
                return "row_changed"
            stored = self._objects.files(subject.folder)
            if subject.address(sha256) in stored:
                return "in_place"
            legacy = _legacy_photo_address(subject)
            if legacy not in stored:
                return "missing"
            content = self._objects.read(legacy)
            if _sha256(content) != sha256:
                return "mismatched"
            self._objects.put(subject.address(sha256), content, OUTPUT_MEDIA_TYPE)
            return "copied"

    def _sweep(self, subject: Subject, store: ProfileImageStore) -> None:
        """Remove every object in the subject's folder that its row does not name.

        Every writer of the folder holds the same lock: ``replace`` from
        before it writes its object until its row names it, the copy of an
        earlier photo while it checks the row and writes, and ``erase``. So
        while this holds the lock, no object in the folder is one a row is
        about to name.
        """

        with store.locked(subject.kind, subject.id) as rows:
            row = rows.get_many(subject.kind, [subject.id]).get(subject.id)
            named = subject.address(row.sha256) if row is not None else None
            for path in self._objects.files(subject.folder):
                if path != named:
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
