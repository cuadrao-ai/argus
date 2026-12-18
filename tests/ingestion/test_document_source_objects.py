"""The Supabase Storage adapter's paging, over a fake of storage3's bucket API."""

from __future__ import annotations

import pytest
from argus.domain.ingestion.documents.objects import (
    InMemorySourceObjects,
    SourceStorageUnavailable,
    StoredObject,
    StoredObjectMissing,
    SupabaseSourceObjects,
    carry,
    place,
)
from faker import Faker
from storage3.exceptions import StorageApiError


class PagedBucket:
    """storage3's list: one folder level per call, ``limit`` entries from
    ``offset``, folders as entries without an id."""

    def __init__(self, paths: set[str]) -> None:
        self.paths, self.removed, self.calls = paths, [], 0

    def list(self, prefix: str, options: dict) -> list[dict]:
        self.calls += 1
        level = sorted(
            {
                p[len(prefix) + 1 :].split("/", 1)[0]
                for p in self.paths
                if p.startswith(f"{prefix}/")
            }
        )
        page = level[options["offset"] : options["offset"] + options["limit"]]
        return [
            {"name": name, "id": None if f"{prefix}/{name}" not in self.paths else name}
            for name in page
        ]

    def remove(self, paths: list[str]) -> list[dict]:
        assert len(paths) <= 1000
        self.removed.append(len(paths))
        self.paths -= set(paths)
        return []


class Storage:
    def __init__(self, bucket: PagedBucket) -> None:
        self.bucket = bucket

    def from_(self, name: str) -> PagedBucket:
        assert name == "financial-document-sources"
        return self.bucket


def test_delete_pages_through_more_than_a_thousand_objects_and_folders() -> None:
    owner = "u"
    mine = {f"{owner}/c{i // 1200}/{i:064x}" for i in range(2500)}
    theirs = {"v/c0/" + "0" * 64}
    bucket = PagedBucket(mine | theirs)
    SupabaseSourceObjects(Storage(bucket)).delete(f"{owner}/")
    assert bucket.paths == theirs
    assert sum(bucket.removed) == 2500
    assert max(bucket.removed) == 1000


def test_storage_failures_surface_as_one_retryable_kind() -> None:
    class Down(PagedBucket):
        def download(self, path: str) -> bytes:
            raise ConnectionError("refused")

        def upload(self, *args: object) -> None:
            raise ConnectionError("refused")

    objects = SupabaseSourceObjects(Storage(Down(set())))
    with pytest.raises(SourceStorageUnavailable):
        objects.get("u/c/" + "0" * 64)
    with pytest.raises(SourceStorageUnavailable):
        objects.put("u/c/" + "0" * 64, b"%PDF-", "application/pdf")


class CopyBucket(PagedBucket):
    """storage3's copy and info: a missing source is a 404, a destination
    already there a 409, each raised as the client raises it."""

    def copy(self, from_path: str, to_path: str) -> dict:
        if from_path not in self.paths:
            raise StorageApiError("Object not found", "not_found", 404)
        if to_path in self.paths:
            raise StorageApiError("The resource already exists", "Duplicate", "409")
        self.paths.add(to_path)
        return {"Key": to_path}

    def info(self, path: str) -> dict:
        if path not in self.paths:
            raise StorageApiError("Object not found", "not_found", "404")
        return {"name": path}


@pytest.mark.parametrize(
    ("stored", "answer"),
    [
        ({"a"}, "created"),
        ({"a", "b"}, "present"),
        (set(), "missing"),
        # A refused copy does not say that its source is there.
        ({"b"}, "missing"),
    ],
)
def test_copy_says_what_it_did(stored: set[str], answer: str) -> None:
    bucket = CopyBucket(set(stored))
    objects = SupabaseSourceObjects(Storage(bucket))
    assert objects.copy("a", "b") == answer
    assert bucket.paths == stored | ({"b"} if answer == "created" else set())
    assert objects.exists("a") == ("a" in stored)


def test_a_copy_or_a_question_storage_refuses_is_retryable() -> None:
    class Down(PagedBucket):
        def copy(self, from_path: str, to_path: str) -> dict:
            raise StorageApiError("Internal Server Error", "InternalError", 500)

        def info(self, path: str) -> dict:
            raise ConnectionError("refused")

    objects = SupabaseSourceObjects(Storage(Down(set())))
    with pytest.raises(SourceStorageUnavailable):
        objects.copy("a", "b")
    with pytest.raises(SourceStorageUnavailable):
        objects.exists("a")


def test_a_stored_object_is_carried_without_its_bytes() -> None:
    fake = Faker()
    objects = InMemorySourceObjects()
    content = fake.binary(length=64)
    stored = StoredObject("a", fake.sha256(), len(content))
    objects.objects["a"] = content
    assert carry(objects, stored, "a") == (stored, False)
    there, created = carry(objects, stored, "b")
    assert (there.path, there.sha256, created) == ("b", stored.sha256, True)
    assert carry(objects, stored, "b")[1] is False
    assert objects.objects == {"a": content, "b": content}
    # At its own path a stored object was proven by its caller: nothing is asked.
    place(objects, "missing", StoredObject("missing", stored.sha256, 1), "application/pdf")
    for path in ("gone", "elsewhere"):
        with pytest.raises(StoredObjectMissing):
            carry(objects, StoredObject("gone", stored.sha256, 1), path)
    assert set(objects.objects) == {"a", "b"}
