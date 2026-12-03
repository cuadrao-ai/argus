"""A person's photo is stored at an address its version names. Write order:
the object, then the row, then what the row stopped naming, so a failure
half-way never leaves a row naming nothing."""

from __future__ import annotations

import hashlib
from urllib.parse import urlsplit

import pytest
from argus.domain.profile_images import (
    ProfileImages,
    ProfileImageStorageUnavailable,
    person,
)
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.service import Picture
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
