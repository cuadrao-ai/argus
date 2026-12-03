"""Photos stored before each version had its own address are moved to it by a
pass that can run again, or stop anywhere, and never leaves a person without
their photo."""

from __future__ import annotations

import hashlib
from urllib.parse import urlsplit

import pytest
from argus.domain.profile_images import ProfileImages, person
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.service import PhotoAddressBackfill
from argus.domain.profile_images.store import InMemoryProfileImageStore
from loguru import logger

from tests.profile_images.pictures import png


class _Bucket(InMemoryProfileImageObjects):
    """Fails the write or the removal after ``allowed`` of them have worked."""

    def __init__(self) -> None:
        super().__init__()
        self.puts_allowed: int | None = None
        self.removals_allowed: int | None = None

    def put(self, path, content, media_type):  # noqa: ANN001, ANN201
        if self.puts_allowed == 0:
            raise ConnectionError("bucket down")
        if self.puts_allowed is not None:
            self.puts_allowed -= 1
        super().put(path, content, media_type)

    def remove(self, path: str) -> None:
        if self.removals_allowed == 0:
            raise ConnectionError("bucket down")
        if self.removals_allowed is not None:
            self.removals_allowed -= 1
        super().remove(path)


class _Stored:
    def __init__(self) -> None:
        self.store = InMemoryProfileImageStore()
        self.objects = _Bucket()
        self.images = ProfileImages(self.store, self.objects)

    def old_photo(self, user: str, photo: bytes) -> str:
        """A photo as a server stored it before versioned addresses."""

        address = f"people/{user}/256.webp"
        self.objects.put(address, photo, "image/webp")
        self.store.save("person", user, hashlib.sha256(photo).hexdigest())
        return address

    def served(self, user: str) -> bytes | None:
        """The bytes a reader of this person's photo downloads, if any."""

        picture = self.images.pictures("person", [user])[user]
        if picture is None:
            return None
        photo = self.objects.read(urlsplit(picture.url).path.lstrip("/"))
        assert hashlib.sha256(photo).hexdigest() == picture.version
        return photo


@pytest.fixture
def stored() -> _Stored:
    return _Stored()


@pytest.fixture
def photos(faker) -> dict[str, bytes]:  # noqa: ANN001
    return {faker.uuid4(): faker.binary(length=64) for _ in range(5)}


@pytest.fixture
def old(stored: _Stored, photos: dict[str, bytes]) -> dict[str, str]:
    """Every person's old address."""

    return {user: stored.old_photo(user, photo) for user, photo in photos.items()}


def test_an_old_photo_is_not_served_before_a_pass_and_no_reader_fails(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    assert stored.images.pictures("person", list(photos)) == dict.fromkeys(photos)


def test_a_pass_serves_every_old_photo_and_leaves_the_old_object_for_a_server_still_reading_it(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=5, cleared=0, unresolved=0
    )
    for user, photo in photos.items():
        assert stored.served(user) == photo
        assert stored.objects.read(old[user]) == photo


def test_the_next_pass_removes_the_old_objects_and_a_later_one_changes_nothing(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    stored.images.backfill_photo_addresses()
    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=0, cleared=5, unresolved=0
    )
    assert not set(old.values()) & set(stored.objects.objects)
    assert len(stored.objects.objects) == 5
    settled = dict(stored.objects.objects)

    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=0, cleared=0, unresolved=0
    )
    assert stored.objects.objects == settled
    assert {user: stored.served(user) for user in photos} == photos


def test_a_pass_that_stops_halfway_loses_nothing_and_the_next_one_finishes(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    def old_photos() -> dict[str, bytes]:
        return {user: stored.objects.objects.get(old[user]) for user in photos}

    def served() -> dict[str, bytes]:
        return {
            user: photo
            for user in photos
            if (photo := stored.served(user)) is not None
        }

    stored.objects.puts_allowed = 2
    with pytest.raises(ConnectionError):
        stored.images.backfill_photo_addresses()
    assert old_photos() == photos
    assert len(served()) == 2

    # The pass that finishes the copies removes no old object: a server
    # that still reads the old addresses may be the one serving.
    stored.objects.puts_allowed = None
    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=3, cleared=0, unresolved=0
    )
    assert old_photos() == photos
    assert served() == photos

    stored.objects.removals_allowed = 2
    with pytest.raises(ConnectionError):
        stored.images.backfill_photo_addresses()
    assert served() == photos

    stored.objects.removals_allowed = None
    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=0, cleared=3, unresolved=0
    )
    assert served() == photos
    assert not set(old.values()) & set(stored.objects.objects)
    assert len(stored.objects.objects) == 5


def test_an_old_object_that_is_not_the_rows_photo_is_counted_and_left_alone(
    stored: _Stored, faker  # noqa: ANN001
) -> None:
    user = faker.uuid4()
    address = stored.old_photo(user, faker.binary(length=64))
    newer = faker.binary(length=64)
    stored.objects.put(address, newer, "image/webp")
    before = dict(stored.objects.objects)

    for _ in range(2):
        assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
            copied=0, cleared=0, unresolved=1
        )
        assert stored.objects.objects == before
        assert stored.served(user) is None


def test_a_copy_that_is_not_the_rows_photo_is_made_again_and_never_costs_the_old_object(
    stored: _Stored, faker  # noqa: ANN001
) -> None:
    user, photo = faker.uuid4(), faker.binary(length=64)
    address = stored.old_photo(user, photo)
    version = hashlib.sha256(photo).hexdigest()
    stored.objects.put(person(user).address(version), b"cut short", "image/webp")

    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=1, cleared=0, unresolved=0
    )
    assert stored.served(user) == photo
    assert stored.objects.read(address) == photo


def test_a_photo_uploaded_to_its_versioned_address_is_left_alone(
    stored: _Stored, faker  # noqa: ANN001
) -> None:
    user = faker.uuid4()
    stored.images.replace(person(user), png(), "image/png")
    before = dict(stored.objects.objects)

    assert stored.images.backfill_photo_addresses() == PhotoAddressBackfill(
        copied=0, cleared=0, unresolved=0
    )
    assert stored.objects.objects == before


def test_a_pass_logs_its_counts_and_names_no_person(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    lines: list[str] = []
    sink = logger.add(
        lambda message: lines.append(f"{message.record['message']} {message.record['extra']}"),
        level="DEBUG",
    )
    try:
        stored.images.backfill_photo_addresses()
    finally:
        logger.remove(sink)

    assert any("copied=5 cleared=0 unresolved=0" in line for line in lines)
    assert not any(user in line for user in photos for line in lines)
