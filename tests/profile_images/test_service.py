"""A person's photo is stored at an address its version names. Write order:
the object, then the row, then what the row stopped naming, so a failure
half-way never leaves a row naming nothing. Writers of one subject take turns,
so neither removes the object the other's row names."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest
from argus.domain.profile_images import (
    ProfileImages,
    ProfileImageStorageUnavailable,
    business,
    person,
)
from argus.domain.profile_images.images import CENTERED_FILL, square_webp
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.service import Picture, Subject
from argus.domain.profile_images.store import InMemoryProfileImageStore

from tests.profile_images.pictures import png, webp


class _StoreDown(InMemoryProfileImageStore):
    def save(self, kind, subject_id, sha256):  # noqa: ANN001, ANN201
        raise ConnectionError("row store down")


class _RotatingSignatures(InMemoryProfileImageObjects):
    signed = 0

    def signed_urls(self, paths, expires_in):  # noqa: ANN001, ANN201
        self.signed += 1
        return {
            path: f"https://storage.example.test/{path}?token={self.signed}"
            for path in super().signed_urls(paths, expires_in)
        }


class _BucketDown(InMemoryProfileImageObjects):
    def remove(self, path: str) -> None:
        raise ConnectionError("bucket down")


class _RemovalFailsOnce(InMemoryProfileImageObjects):
    failed = False

    def remove(self, path: str) -> None:
        if not self.failed:
            self.failed = True
            raise ConnectionError("bucket down")
        super().remove(path)


class Held(InMemoryProfileImageObjects):
    """Holds the first writer at one call on the bucket, until the second
    writer is done or has been kept waiting."""

    KEPT_WAITING_SECONDS = 0.5

    def __init__(self) -> None:
        super().__init__()
        self.first: int | None = None
        self.held = threading.Event()
        self.second_done = threading.Event()

    def _hold(self) -> None:
        if threading.get_ident() == self.first:
            self.held.set()
            self.second_done.wait(self.KEPT_WAITING_SECONDS)


class HeldAtCleanup(Held):
    """Holds the first writer where it is about to list the folder for its
    cleanup."""

    def files(self, folder: str) -> list[str]:
        self._hold()
        return super().files(folder)


class HeldAtWrite(Held):
    """Holds the first writer where it is about to store its object."""

    def put(self, path, content, media_type):  # noqa: ANN001, ANN201
        self._hold()
        super().put(path, content, media_type)


class _NextWriterWaiting(InMemoryProfileImageStore):
    """Runs ``next_writer`` the moment the lock is first let go, as a writer
    on another server that was waiting for it would."""

    next_writer: Callable[[], None] | None = None

    @contextmanager
    def locked(self, kind, subject_id) -> Iterator[InMemoryProfileImageStore]:  # noqa: ANN001
        with super().locked(kind, subject_id) as rows:
            yield rows
        if self.next_writer is not None:
            waiting, self.next_writer = self.next_writer, None
            waiting()


def overlap(
    objects: Held, first: Callable[[], None], second: Callable[[], None]
) -> None:
    """Start ``second`` while ``first`` is where ``objects`` holds it, the
    order in which two servers can serve one person."""

    def run_first() -> None:
        objects.first = threading.get_ident()
        first()

    def run_second() -> None:
        try:
            second()
        finally:
            objects.second_done.set()

    with ThreadPoolExecutor(max_workers=2) as writers:
        began = writers.submit(run_first)
        assert objects.held.wait(10)
        followed = writers.submit(run_second)
        began.result(timeout=30)
        followed.result(timeout=30)


@pytest.fixture
def user(faker) -> str:  # noqa: ANN001
    return faker.uuid4()


def stored_at(picture: Picture | None) -> str:
    """The bucket address the picture's URL downloads."""

    assert picture is not None
    return urlsplit(picture.url).path.lstrip("/")


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_a_failed_row_write_leaves_an_object_but_no_url(user: str) -> None:
    objects = InMemoryProfileImageObjects()
    images = ProfileImages(_StoreDown(), objects)
    with pytest.raises(ConnectionError):
        images.replace(person(user), png(), "image/png")
    assert len(objects.objects) == 1
    assert images.url(person(user)) is None


def test_a_failed_object_removal_still_forgets_the_row(user: str) -> None:
    objects = _BucketDown()
    images = ProfileImages(InMemoryProfileImageStore(), objects)
    images.replace(person(user), png(), "image/png")
    with pytest.raises(ConnectionError):
        images.remove(person(user))
    assert images.url(person(user)) is None
    assert len(objects.objects) == 1


def test_the_version_outlives_the_signature_and_moves_only_with_the_picture(
    user: str,
) -> None:
    images = ProfileImages(InMemoryProfileImageStore(), _RotatingSignatures())

    def picture():  # noqa: ANN202
        return images.pictures("person", [user])[user]

    assert picture() is None
    images.replace(person(user), png(), "image/png")
    first, again = picture(), picture()
    assert first.url != again.url
    assert first.version == again.version
    images.replace(person(user), png(), "image/png")
    assert picture().version == first.version
    images.replace(person(user), webp(64, 64), "image/webp")
    assert picture().version != first.version


def test_a_replaced_photo_is_stored_at_a_new_address_and_the_old_address_is_gone(
    user: str,
) -> None:
    objects = _RotatingSignatures()
    images = ProfileImages(InMemoryProfileImageStore(), objects)

    def picture() -> Picture | None:
        return images.pictures("person", [user])[user]

    images.replace(person(user), png(), "image/png")
    first = picture()
    first_address = stored_at(first)
    first_photo = objects.read(first_address)
    assert sha256(first_photo) == first.version

    images.replace(person(user), webp(64, 64), "image/webp")
    second = picture()
    assert stored_at(second) != first_address
    assert sha256(objects.read(stored_at(second))) == second.version
    assert set(objects.objects) == {stored_at(second)}
    with pytest.raises(ProfileImageStorageUnavailable):
        objects.read(first_address)

    # The same photo again is the same version at the same address.
    images.replace(person(user), png(), "image/png")
    assert stored_at(picture()) == first_address
    assert objects.objects == {first_address: first_photo}


def test_a_reader_is_never_given_a_version_whose_address_is_missing(
    user: str, faker  # noqa: ANN001
) -> None:
    other = faker.uuid4()
    objects = InMemoryProfileImageObjects()
    images = ProfileImages(InMemoryProfileImageStore(), objects)
    images.replace(person(user), png(), "image/png")
    images.replace(person(other), webp(64, 64), "image/webp")
    lost = stored_at(images.pictures("person", [user])[user])

    del objects.objects[lost]

    shown = images.pictures("person", [user, other])
    assert shown[user] is None
    assert shown[other] is not None
    assert objects.read(stored_at(shown[other]))


def test_a_cleanup_that_fails_keeps_the_new_photo_and_the_next_write_removes_the_leftover(
    user: str,
) -> None:
    objects = _RemovalFailsOnce()
    images = ProfileImages(InMemoryProfileImageStore(), objects)

    def picture() -> Picture | None:
        return images.pictures("person", [user])[user]

    images.replace(person(user), png(), "image/png")
    with pytest.raises(ConnectionError):
        images.replace(person(user), webp(64, 64), "image/webp")
    second = picture()
    assert sha256(objects.read(stored_at(second))) == second.version
    assert len(objects.objects) == 2

    images.replace(person(user), png(120, 120), "image/png")
    assert set(objects.objects) == {stored_at(picture())}


def test_removing_or_erasing_a_photo_empties_that_persons_folder_only(
    user: str, faker  # noqa: ANN001
) -> None:
    other = faker.uuid4()
    objects = _RemovalFailsOnce()
    objects.failed = True
    images = ProfileImages(InMemoryProfileImageStore(), objects)
    images.replace(person(other), png(), "image/png")
    theirs = dict(objects.objects)

    for forget in (images.remove, images.erase):
        images.replace(person(user), png(), "image/png")
        objects.failed = False
        with pytest.raises(ConnectionError):
            images.replace(person(user), webp(64, 64), "image/webp")
        assert len(objects.objects) == 3
        forget(person(user))
        assert objects.objects == theirs
        forget(person(user))
        assert objects.objects == theirs


@pytest.mark.parametrize("first", ["replace", "remove"])
def test_two_writers_of_one_photo_at_once_leave_the_photo_the_row_names(
    user: str, first: str
) -> None:
    objects = HeldAtCleanup()
    store = InMemoryProfileImageStore()
    one, other = ProfileImages(store, objects), ProfileImages(store, objects)
    one.replace(person(user), png(120, 120), "image/png")

    overlap(
        objects,
        (lambda: one.replace(person(user), png(), "image/png"))
        if first == "replace"
        else (lambda: one.remove(person(user))),
        lambda: other.replace(person(user), webp(64, 64), "image/webp"),
    )

    shown = other.pictures("person", [user])[user]
    assert sha256(objects.read(stored_at(shown))) == shown.version
    assert set(objects.objects) == {stored_at(shown)}


@pytest.mark.parametrize("subject_of", [person, business])
def test_a_picture_stored_while_its_subject_is_erased_goes_with_the_rest(
    user: str, subject_of: Callable[[str], Subject]
) -> None:
    subject = subject_of(user)
    objects = HeldAtWrite()
    store = InMemoryProfileImageStore()
    one, other = ProfileImages(store, objects), ProfileImages(store, objects)

    overlap(
        objects,
        lambda: one.replace(subject, png(), "image/png"),
        lambda: other.erase(subject),
    )

    assert objects.objects == {}


def test_a_writer_let_in_before_the_first_one_cleans_up_keeps_its_photo(user: str) -> None:
    objects = InMemoryProfileImageObjects()
    store = _NextWriterWaiting()
    images = ProfileImages(store, objects)
    images.replace(person(user), png(120, 120), "image/png")
    store.next_writer = lambda: images.replace(person(user), webp(64, 64), "image/webp")

    images.replace(person(user), png(), "image/png")

    shown = images.pictures("person", [user])[user]
    assert sha256(objects.read(stored_at(shown))) == shown.version
    assert shown.version == sha256(square_webp(webp(64, 64), "image/webp", CENTERED_FILL))
    assert set(objects.objects) == {stored_at(shown)}


def test_a_removal_cleaned_up_after_a_later_upload_keeps_that_upload(faker) -> None:  # noqa: ANN001
    """A Business logo's objects go once the removal's transaction commits,
    and another server can store a logo before then."""

    logo = business(faker.uuid4())
    objects = InMemoryProfileImageObjects()
    images = ProfileImages(InMemoryProfileImageStore(), objects)
    images.replace(logo, png(), "image/png")
    after_commit: list[Callable[[], None]] = []

    images.remove(logo, after_commit=after_commit.append)
    images.replace(logo, webp(64, 64), "image/webp")
    for cleanup in after_commit:
        cleanup()

    shown = images.pictures("business", [logo.id])[logo.id]
    assert shown is not None
    assert sha256(objects.objects[logo.address(shown.version)]) == shown.version
