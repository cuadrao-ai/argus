"""The Supabase bucket adapter: storage and transport failures become one
retryable error; anything else is a bug and propagates."""

from __future__ import annotations

import httpx
import pytest
from argus.domain.profile_images import ProfileImageStorageUnavailable
from argus.domain.profile_images.objects import (
    PROFILE_IMAGE_BUCKET,
    SupabaseProfileImageObjects,
)
from pydantic import TypeAdapter
from storage3.exceptions import StorageApiError


class _Bucket:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def upload(self, *args: object, **kwargs: object) -> None:
        raise self.error

    def remove(self, *args: object) -> None:
        raise self.error

    def create_signed_urls(self, *args: object) -> None:
        raise self.error


class _Storage:
    def __init__(self, error: Exception) -> None:
        self.bucket = _Bucket(error)
        self.opened: list[str] = []

    def from_(self, name: str) -> _Bucket:
        self.opened.append(name)
        return self.bucket


@pytest.mark.parametrize(
    "error",
    [
        StorageApiError("object not found", "NotFound", 404),
        httpx.ConnectError("storage away"),
        ConnectionResetError(),
    ],
)
def test_storage_and_transport_failures_are_one_retryable_error(error: Exception) -> None:
    storage = _Storage(error)
    objects = SupabaseProfileImageObjects(storage)
    assert storage.opened == [PROFILE_IMAGE_BUCKET]
    with pytest.raises(ProfileImageStorageUnavailable) as raised:
        objects.put("people/x/256.webp", b"RIFF", "image/webp")
    assert raised.value.__cause__ is error
    with pytest.raises(ProfileImageStorageUnavailable):
        objects.remove("people/x/256.webp")
    with pytest.raises(ProfileImageStorageUnavailable):
        objects.signed_urls(["people/x/256.webp"], 60)
    with pytest.raises(ProfileImageStorageUnavailable):
        objects.all_stored(["people/x/256.webp"])


def test_a_programming_error_is_not_hidden_as_unavailability() -> None:
    objects = SupabaseProfileImageObjects(_Storage(TypeError("bad call")))
    with pytest.raises(TypeError):
        objects.put("people/x/256.webp", b"RIFF", "image/webp")


def test_nothing_to_sign_makes_no_call() -> None:
    objects = SupabaseProfileImageObjects(_Storage(AssertionError("called")))
    assert objects.signed_urls([], 60) == {}


class _OneObjectMissing(_Bucket):
    """A bucket whose client cannot read a batch answer that reports a
    missing object, as the real one cannot."""

    def __init__(self, stored: set[str], single: Exception | None = None) -> None:
        self.stored, self.single = stored, single
        self.batches = 0

    def create_signed_urls(self, paths: list[str], expires_in: int) -> list[dict]:
        self.batches += 1
        if set(paths) - self.stored:
            TypeAdapter(list[str]).validate_python([None])
        return [
            {"path": path, "error": None, "signedURL": f"https://signed.test/{path}"}
            for path in paths
        ]

    def create_signed_url(self, path: str, expires_in: int) -> dict:
        if self.single is not None:
            raise self.single
        if path not in self.stored:
            raise StorageApiError("Object not found", "not_found", 404)
        return {"signedURL": f"https://signed.test/{path}"}


def _objects_over(bucket: _Bucket) -> SupabaseProfileImageObjects:
    storage = _Storage(AssertionError("unused"))
    storage.bucket = bucket
    return SupabaseProfileImageObjects(storage)


def test_a_missing_object_gets_no_url_and_costs_no_other_object_its_url(faker) -> None:  # noqa: ANN001
    here, also_here, missing = (f"people/{faker.uuid4()}/{faker.sha256()}.webp" for _ in range(3))
    objects = _objects_over(_OneObjectMissing({here, also_here}))
    assert objects.signed_urls([here, also_here], 60) == {
        here: f"https://signed.test/{here}",
        also_here: f"https://signed.test/{also_here}",
    }
    assert objects.signed_urls([here, missing, also_here], 60) == {
        here: f"https://signed.test/{here}",
        also_here: f"https://signed.test/{also_here}",
    }


def test_whether_every_object_is_stored_is_one_call_and_never_one_per_object(faker) -> None:  # noqa: ANN001
    here, also_here, missing = (f"people/{faker.uuid4()}/{faker.sha256()}.webp" for _ in range(3))
    bucket = _OneObjectMissing({here, also_here}, AssertionError("asked one by one"))
    objects = _objects_over(bucket)
    assert objects.all_stored([here, also_here]) is True
    assert objects.all_stored([here, missing, also_here]) is False
    assert bucket.batches == 2
    assert objects.all_stored([]) is True
    assert bucket.batches == 2


def test_a_storage_failure_while_signing_one_by_one_is_still_unavailability(faker) -> None:  # noqa: ANN001
    path = f"people/{faker.uuid4()}/{faker.sha256()}.webp"
    refused = StorageApiError("storage away", "InternalError", 500)
    objects = _objects_over(_OneObjectMissing(set(), refused))
    with pytest.raises(ProfileImageStorageUnavailable):
        objects.signed_urls([path], 60)


def test_a_folder_lists_its_own_objects_past_one_page_and_no_folder_inside_it(faker) -> None:  # noqa: ANN001
    folder = f"business/{faker.uuid4()}/"
    names = [f"{index:03}.webp" for index in range(130)]
    asked: list[tuple[str, dict]] = []

    class _Listed(_Bucket):
        def list(self, path: str, options: dict) -> list[dict]:
            asked.append((path, options))
            rows = [{"name": "identity", "id": None}, *({"name": name, "id": name} for name in names)]
            return rows[options["offset"] : options["offset"] + options["limit"]]

    objects = _objects_over(_Listed(AssertionError("unused")))
    assert objects.files(folder) == [folder + name for name in names]
    assert {path for path, _ in asked} == {folder.rstrip("/")}
