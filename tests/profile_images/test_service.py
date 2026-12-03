"""Write order: the object before the row on replace, the row before the
object on remove, so a failure half-way never leaves a row naming nothing."""

from __future__ import annotations

import hashlib

import pytest
from argus.domain.profile_images import ProfileImages, person
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.store import InMemoryProfileImageStore

from tests.profile_images.pictures import png, webp

ALICE = "11111111-1111-1111-1111-111111111111"


class _StoreDown(InMemoryProfileImageStore):
    def save(self, kind, subject_id, sha256):  # noqa: ANN001, ANN201
        raise ConnectionError("row store down")


class _RotatingSignatures(InMemoryProfileImageObjects):
    signed = 0

    def signed_urls(self, paths, expires_in):  # noqa: ANN001, ANN201
        self.signed += 1
        return {
            path: f"https://storage.example.test/{path}?token={self.signed}"
            for path in paths
        }


class _BucketDown(InMemoryProfileImageObjects):
    def remove(self, path: str) -> None:
        raise ConnectionError("bucket down")


def test_a_failed_row_write_leaves_an_object_but_no_url() -> None:
    objects = InMemoryProfileImageObjects()
    images = ProfileImages(_StoreDown(), objects)
    with pytest.raises(ConnectionError):
        images.replace(person(ALICE), png(), "image/png")
    assert set(objects.objects) == {person(ALICE).path}
    assert images.url(person(ALICE)) is None


def test_a_failed_object_removal_still_forgets_the_row() -> None:
    store, objects = InMemoryProfileImageStore(), _BucketDown()
    images = ProfileImages(store, objects)
    objects.objects[person(ALICE).path] = b"RIFF"
    store.save("person", ALICE, "a" * 64)
    with pytest.raises(ConnectionError):
        images.remove(person(ALICE))
    assert images.url(person(ALICE)) is None
    assert set(objects.objects) == {person(ALICE).path}


def test_the_version_outlives_the_signature_and_moves_only_with_the_picture() -> None:
    images = ProfileImages(InMemoryProfileImageStore(), _RotatingSignatures())

    def picture():  # noqa: ANN202
        return images.pictures("person", [ALICE])[ALICE]

    assert picture() is None
    images.replace(person(ALICE), png(), "image/png")
    first, again = picture(), picture()
    assert first.url != again.url
    assert first.version == again.version
    # A client holds a download only when its bytes hash to the version.
    stored = images.objects.read(person(ALICE).path)
    assert first.version == hashlib.sha256(stored).hexdigest()
    images.replace(person(ALICE), png(), "image/png")
    assert picture().version == first.version
    images.replace(person(ALICE), webp(64, 64), "image/webp")
    assert picture().version != first.version
