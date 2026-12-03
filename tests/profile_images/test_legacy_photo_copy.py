"""Photos stored before each version had its own address are copied to it by
one pass when the API starts. The pass removes nothing, can run again or stop
anywhere, and never keeps the API from starting. A start with too little time
for every photo copies the oldest it can, so the starts after it finish."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from argus.api import profile_images as api
from argus.domain.profile_images import ProfileImages, person
from argus.domain.profile_images.objects import (
    InMemoryProfileImageObjects,
    ProfileImageStorageUnavailable,
)
from argus.domain.profile_images.service import LegacyPhotoCopy
from argus.domain.profile_images.store import InMemoryProfileImageStore
from loguru import logger

from tests.profile_images.pictures import png, webp
from tests.profile_images.test_service import HeldAtWrite, overlap


class _Bucket(InMemoryProfileImageObjects):
    """Records each call. On request it refuses every call, holds every call
    until released, or fails the writes after some have worked."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[str] = []
        self.down = False
        self.released = threading.Event()
        self.released.set()
        self.puts_allowed: int | None = None

    def _ask(self, call: str) -> None:
        self.asked.append(call)
        self.released.wait()
        if self.down:
            raise ProfileImageStorageUnavailable("ConnectError")

    def put(self, path, content, media_type):  # noqa: ANN001, ANN201
        self._ask("put")
        if self.puts_allowed == 0:
            raise ConnectionError(f"bucket down at {path}")
        if self.puts_allowed is not None:
            self.puts_allowed -= 1
        super().put(path, content, media_type)

    def files(self, folder: str) -> list[str]:
        self._ask("files")
        return super().files(folder)

    def read(self, path: str) -> bytes:
        self._ask("read")
        return super().read(path)

    def remove(self, path: str) -> None:
        self._ask("remove")
        super().remove(path)

    def signed_urls(self, paths, expires_in):  # noqa: ANN001, ANN201
        self._ask("signed_urls")
        signed = super().signed_urls(paths, expires_in)
        if len(signed) < len(paths):
            # The real bucket answers a batch with a missing object one path
            # at a time.
            for _ in paths:
                self._ask("signed_url")
        return signed

    def all_stored(self, paths):  # noqa: ANN001, ANN201
        self._ask("all_stored")
        return super().all_stored(paths)


class _Rows(InMemoryProfileImageStore):
    down = False
    #: Runs once the pass has its list of rows, as a write on another server would.
    after_listing: Callable[[], None] | None = None

    def all_rows(self, kind):  # noqa: ANN001, ANN201
        """Newest first, as no reader of the pass may rely on. Each row was
        saved a second after the one before it."""

        if self.down:
            raise ConnectionError("row store down")
        first = datetime(2026, 1, 1, tzinfo=timezone.utc)
        aged = {
            user: replace(row, updated_at=first + timedelta(seconds=age))
            for age, (user, row) in enumerate(super().all_rows(kind).items())
        }
        if self.after_listing is not None:
            self.after_listing()
        return dict(reversed(aged.items()))


class _Stored:
    def __init__(self) -> None:
        self.store = _Rows()
        self.objects = _Bucket()
        self.images = ProfileImages(self.store, self.objects)

    def old_photo(self, user: str, photo: bytes) -> str:
        """A photo as a server stored it before versioned addresses."""

        address = f"people/{user}/256.webp"
        self.objects.objects[address] = photo
        self.store.save("person", user, hashlib.sha256(photo).hexdigest())
        return address

    def served(self, user: str) -> bytes | None:
        """The bytes a reader of this person's photo downloads, if any."""

        picture = self.images.pictures("person", [user])[user]
        if picture is None:
            return None
        photo = self.objects.objects[urlsplit(picture.url).path.lstrip("/")]
        assert hashlib.sha256(photo).hexdigest() == picture.version
        return photo

    def served_to(self, users: dict[str, bytes]) -> dict[str, bytes]:
        return {user: photo for user in users if (photo := self.served(user)) is not None}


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


@pytest.fixture
def lines() -> Iterator[list[str]]:
    """Everything logged, with what each line carries beside its message."""

    written: list[str] = []
    sink = logger.add(
        lambda message: written.append(
            f"{message.record['message']} {message.record['extra']}"
        ),
        level="DEBUG",
    )
    yield written
    logger.remove(sink)


def test_an_old_photo_is_not_served_before_a_pass_and_no_reader_fails(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    assert stored.images.pictures("person", list(photos)) == dict.fromkeys(photos)


def test_a_pass_serves_every_old_photo_and_leaves_the_old_object_where_an_earlier_server_reads_it(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=5, missing=0, mismatched=0, unreached=0
    )
    assert stored.served_to(photos) == photos
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos
    assert "remove" not in stored.objects.asked


def test_a_later_pass_changes_nothing_and_asks_the_bucket_one_question(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    stored.images.copy_legacy_photos()
    settled = dict(stored.objects.objects)
    assert len(settled) == 10

    for _ in range(2):
        stored.objects.asked.clear()
        assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
            copied=0, missing=0, mismatched=0, unreached=0
        )
        # Whether the photos are in place, in one call. No folder listed, no
        # photo downloaded or written.
        assert len(stored.objects.asked) == 1
        assert stored.objects.objects == settled
    assert stored.served_to(photos) == photos


def test_a_pass_that_fails_halfway_loses_nothing_and_the_next_one_finishes(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    stored.objects.puts_allowed = 2
    with pytest.raises(ConnectionError):
        stored.images.copy_legacy_photos()
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos
    assert len(stored.served_to(photos)) == 2

    stored.objects.puts_allowed = None
    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=3, missing=0, mismatched=0, unreached=0
    )
    assert stored.served_to(photos) == photos
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos
    assert "remove" not in stored.objects.asked


def test_a_pass_told_to_stop_copies_no_further_photo_and_the_next_one_finishes(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    def stop_after_the_first_copy() -> bool:
        return "put" in stored.objects.asked

    assert stored.images.copy_legacy_photos(stop_after_the_first_copy) == LegacyPhotoCopy(
        copied=1, missing=0, mismatched=0, unreached=4
    )
    assert len(stored.served_to(photos)) == 1

    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=4, missing=0, mismatched=0, unreached=0
    )
    assert stored.served_to(photos) == photos


def test_rows_with_no_photo_to_copy_are_counted_and_skipped_and_the_rest_are_copied(
    stored: _Stored,
    photos: dict[str, bytes],
    old: dict[str, str],
    lines: list[str],
) -> None:
    no_object, another_photo, *fine = photos
    del stored.objects.objects[old[no_object]]
    stored.objects.objects[old[another_photo]] = b"another photo"
    before = dict(stored.objects.objects)

    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=3, missing=1, mismatched=1, unreached=0
    )
    assert stored.served_to(photos) == {user: photos[user] for user in fine}
    for _ in range(2):
        assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
            copied=0, missing=1, mismatched=1, unreached=0
        )
    assert before.items() <= stored.objects.objects.items()
    assert len(stored.objects.objects) == len(before) + 3
    assert "remove" not in stored.objects.asked

    assert any("copied=3 missing=1 mismatched=1 unreached=0" in line for line in lines)
    assert not any(user in line for user in photos for line in lines)


def test_a_photo_uploaded_to_its_versioned_address_is_left_alone(
    stored: _Stored, faker  # noqa: ANN001
) -> None:
    user = faker.uuid4()
    stored.images.replace(person(user), png(), "image/png")
    before = dict(stored.objects.objects)

    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=0, missing=0, mismatched=0, unreached=0
    )
    assert stored.objects.objects == before


def test_a_photo_whose_row_is_gone_when_the_pass_reaches_it_is_not_copied(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    """A removal deletes the row first and the objects after, so a pass can
    hold a row that is already gone."""

    gone = next(iter(photos))
    stored.store.after_listing = lambda: stored.store.delete("person", gone)

    done = stored.images.copy_legacy_photos()

    assert done == LegacyPhotoCopy(
        copied=len(photos) - 1, missing=0, mismatched=0, unreached=0
    )
    assert stored.objects.files(f"people/{gone}/") == [old[gone]]


def test_a_person_erased_while_their_old_photo_is_copied_keeps_no_photo(faker) -> None:  # noqa: ANN001
    """Account deletion erases the folder and records it; the row goes later."""

    user, photo = faker.uuid4(), faker.binary(length=64)
    objects = HeldAtWrite()
    store = InMemoryProfileImageStore()
    images = ProfileImages(store, objects)
    objects.objects[f"people/{user}/256.webp"] = photo
    store.save("person", user, hashlib.sha256(photo).hexdigest())

    overlap(objects, images.copy_legacy_photos, lambda: images.erase(person(user)))

    assert objects.objects == {}


def test_only_the_persons_own_next_upload_removes_their_old_object(
    stored: _Stored, photos: dict[str, bytes], old: dict[str, str]
) -> None:
    stored.images.copy_legacy_photos()
    replaced, *others = photos

    stored.images.replace(person(replaced), webp(64, 64), "image/webp")

    assert old[replaced] not in stored.objects.objects
    assert len(stored.objects.files(person(replaced).folder)) == 1
    assert {user: stored.objects.objects[old[user]] for user in others} == {
        user: photos[user] for user in others
    }


@pytest.fixture
def many(stored: _Stored, faker) -> dict[str, bytes]:  # noqa: ANN001
    """More old photos than one start has time for, oldest first."""

    photos = {faker.uuid4(): faker.binary(length=64) for _ in range(130)}
    for user, photo in photos.items():
        stored.old_photo(user, photo)
    return photos


@pytest.mark.parametrize("uncopyable", [0, 2])
def test_starts_that_each_run_out_of_time_copy_the_oldest_photos_until_none_is_left(
    stored: _Stored, many: dict[str, bytes], uncopyable: int
) -> None:
    """With or without photos among the oldest that no pass can copy: one
    with no object and one whose object is another photo."""

    oldest = list(many)
    if uncopyable:
        del stored.objects.objects[f"people/{oldest[0]}/256.webp"]
        stored.objects.objects[f"people/{oldest[1]}/256.webp"] = b"another photo"
    copyable = {user: many[user] for user in oldest[uncopyable:]}

    def start() -> LegacyPhotoCopy:
        """A pass with time to ask the bucket 80 questions."""

        began = len(stored.objects.asked)
        return stored.images.copy_legacy_photos(
            lambda: len(stored.objects.asked) - began >= 80
        )

    served: dict[str, bytes] = {}
    starts = 0
    while len(served) < len(copyable):
        done = start()
        starts += 1
        assert done.copied > 0
        assert done.copied + done.unreached <= len(many)
        served = stored.served_to(many)
        assert len(served) >= done.copied
        # The photos served so far are the ones stored longest ago.
        assert list(served) == list(copyable)[: len(served)]
    assert starts > 1
    assert served == copyable
    assert "remove" not in stored.objects.asked

    # In place, the photos cost a start far fewer questions than one each.
    stored.objects.asked.clear()
    assert stored.images.copy_legacy_photos() == LegacyPhotoCopy(
        copied=0, missing=min(uncopyable, 1), mismatched=min(uncopyable, 1), unreached=0
    )
    assert len(stored.objects.asked) <= len(many) // 10 + 15 * uncopyable


@pytest.fixture
def start(
    stored: _Stored, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], None]]:
    """Start the API's picture service as a hosted start does, over these
    rows and this bucket."""

    serving = api.profile_images()
    monkeypatch.setattr(api.api_state, "PERSISTENCE_MODE", "supabase")
    monkeypatch.setattr(
        api.api_state,
        "supabase_gateway",
        SimpleNamespace(client=SimpleNamespace(storage=None)),
    )
    monkeypatch.setattr(api, "PostgresProfileImageStore", lambda pool: stored.store)
    monkeypatch.setattr(api, "SupabaseProfileImageObjects", lambda storage: stored.objects)
    app = SimpleNamespace(state=SimpleNamespace(financial_accounts_pool=object()))
    yield lambda: api.start_profile_images(app)
    api.configure_profile_images(serving)


def _read_through_the_api(stored: _Stored, photos: dict[str, bytes]) -> dict[str, bytes]:
    return {
        user: stored.objects.objects[urlsplit(picture.url).path.lstrip("/")]
        for user, picture in api.pictures("person", list(photos)).items()
        if picture is not None
    }


def test_the_api_starts_with_every_old_photo_served_and_no_old_object_removed(
    stored: _Stored,
    photos: dict[str, bytes],
    old: dict[str, str],
    start: Callable[[], None],
) -> None:
    start()

    assert _read_through_the_api(stored, photos) == photos
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos
    assert "remove" not in stored.objects.asked


def _the_bucket_is_down(stored: _Stored) -> None:
    stored.objects.down = True


def _the_rows_are_down(stored: _Stored) -> None:
    stored.store.down = True


def _a_copy_fails(stored: _Stored) -> None:
    stored.objects.puts_allowed = 2


@pytest.mark.parametrize(
    ("breaks", "error", "served_meanwhile"),
    [
        (_the_bucket_is_down, "ProfileImageStorageUnavailable", 0),
        (_the_rows_are_down, "ConnectionError", 0),
        (_a_copy_fails, "ConnectionError", 2),
    ],
)
def test_the_api_starts_when_the_pass_fails_and_the_next_start_serves_the_photos(
    stored: _Stored,
    photos: dict[str, bytes],
    old: dict[str, str],
    start: Callable[[], None],
    lines: list[str],
    breaks: Callable[[_Stored], None],
    error: str,
    served_meanwhile: int,
) -> None:
    breaks(stored)

    start()

    assert api.profile_images() is not None
    assert any(f"profile_photo_copy_failed error={error}" in line for line in lines)
    assert not any(user in line for user in photos for line in lines)
    stored.objects.down = stored.store.down = False
    stored.objects.puts_allowed = None
    assert len(_read_through_the_api(stored, photos)) == served_meanwhile
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos

    start()
    assert _read_through_the_api(stored, photos) == photos


def test_a_bucket_that_hangs_holds_the_start_only_for_the_time_allowed(
    stored: _Stored,
    photos: dict[str, bytes],
    old: dict[str, str],
    lines: list[str],
) -> None:
    stored.objects.released.clear()
    began = time.monotonic()

    api.copy_legacy_photos(stored.images, seconds=0.05)

    assert time.monotonic() - began < 5
    assert any("profile_photo_copy_timed_out" in line for line in lines)
    assert _served_now(stored, photos) == {}

    # The call that hung comes back after the API has started. The pass ends
    # there: it starts no copy while requests are being served.
    stored.objects.released.set()
    ended = time.monotonic() + 5
    while not any("unreached=5" in line for line in lines):
        assert time.monotonic() < ended
        time.sleep(0.01)
    assert "put" not in stored.objects.asked
    assert {user: stored.objects.objects[old[user]] for user in photos} == photos

    api.copy_legacy_photos(stored.images)
    assert stored.served_to(photos) == photos


def _served_now(stored: _Stored, photos: dict[str, bytes]) -> dict[str, bytes]:
    """What is at the versioned addresses, read without asking the bucket."""

    return {
        user: stored.objects.objects[address]
        for user, photo in photos.items()
        if (address := person(user).address(hashlib.sha256(photo).hexdigest()))
        in stored.objects.objects
    }
