"""Profile pictures in the private ``profile-images`` Storage bucket.

Only the service role reaches the bucket. A reader gets a signed URL that
expires. The service decides each object's address; this is only the bucket.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Protocol
from uuid import UUID

import httpx
from pydantic import ValidationError
from storage3.exceptions import StorageApiError

PROFILE_IMAGE_BUCKET = "profile-images"
_PAGE = 100
#: How long the URLs made only to learn that objects exist would work.
_PROBE_SECONDS = 60


class ProfileImageStorageUnavailable(RuntimeError):
    """Storage could not be reached or refused the call; retrying may succeed."""


class ProfileImageObjects(Protocol):
    def read(self, path: str) -> bytes: ...

    def remove_identity(self, space_id: str) -> None: ...

    def put(self, path: str, content: bytes, media_type: str) -> None:
        """Create or replace the object."""
        ...

    def files(self, folder: str) -> list[str]:
        """The path of every object directly in ``folder``, which ends in ``/``."""
        ...

    def remove(self, path: str) -> None:
        """Remove the object; nothing there is not an error."""
        ...

    def signed_urls(self, paths: Sequence[str], expires_in: int) -> dict[str, str]:
        """A URL that serves the object for ``expires_in`` seconds, per path
        that has an object. A path with none is left out."""
        ...

    def all_stored(self, paths: Sequence[str]) -> bool:
        """Whether every path has an object, in one call however many paths."""
        ...


class InMemoryProfileImageObjects:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def put(self, path: str, content: bytes, media_type: str) -> None:
        with self._lock:
            self.objects[path] = content

    def files(self, folder: str) -> list[str]:
        with self._lock:
            return sorted(
                path
                for path in self.objects
                if path.startswith(folder) and "/" not in path[len(folder) :]
            )

    def remove(self, path: str) -> None:
        with self._lock:
            self.objects.pop(path, None)

    def read(self, path: str) -> bytes:
        with self._lock:
            try:
                return self.objects[path]
            except KeyError:
                raise ProfileImageStorageUnavailable("object_missing") from None

    def remove_identity(self, space_id: str) -> None:
        prefix = _identity_prefix(space_id)
        with self._lock:
            for path in list(self.objects):
                if path.startswith(prefix):
                    del self.objects[path]

    def signed_urls(self, paths: Sequence[str], expires_in: int) -> dict[str, str]:
        with self._lock:
            return {
                path: f"memory://{PROFILE_IMAGE_BUCKET}/{path}?expires_in={expires_in}"
                for path in paths
                if path in self.objects
            }

    def all_stored(self, paths: Sequence[str]) -> bool:
        with self._lock:
            return all(path in self.objects for path in paths)


class SupabaseProfileImageObjects:
    """Supabase Storage through the service-role client (``supabase.Client.storage``)."""

    def __init__(self, storage: Any) -> None:
        self._bucket = storage.from_(PROFILE_IMAGE_BUCKET)

    def put(self, path: str, content: bytes, media_type: str) -> None:
        with _unavailable():
            self._bucket.upload(
                path, content, {"content-type": media_type, "upsert": "true"}
            )

    def files(self, folder: str) -> list[str]:
        found: list[str] = []
        offset = 0
        with _unavailable():
            while True:
                rows = self._bucket.list(
                    folder.rstrip("/"), {"limit": _PAGE, "offset": offset}
                )
                # A folder inside this one is listed with no id.
                found.extend(folder + row["name"] for row in rows if row.get("id"))
                if len(rows) < _PAGE:
                    return found
                offset += len(rows)

    def remove(self, path: str) -> None:
        with _unavailable():
            self._bucket.remove([path])

    def read(self, path: str) -> bytes:
        with _unavailable():
            return self._bucket.download(path)

    def remove_identity(self, space_id: str) -> None:
        prefix = _identity_prefix(space_id)
        with _unavailable():
            previous: list[str] | None = None
            while True:
                rows = self._bucket.list(prefix.rstrip("/"), {"limit": 100, "offset": 0})
                if not rows:
                    return
                if any(not row.get("id") or "/" in row["name"] for row in rows):
                    raise ProfileImageStorageUnavailable("unexpected_identity_object")
                names = [prefix + row["name"] for row in rows]
                if names == previous:
                    raise ProfileImageStorageUnavailable(
                        "identity_delete_not_progressing"
                    )
                self._bucket.remove(names)
                previous = names

    def signed_urls(self, paths: Sequence[str], expires_in: int) -> dict[str, str]:
        if not paths:
            return {}
        with _unavailable():
            signed = self._signed_batch(paths, expires_in)
            if signed is None:
                return {
                    path: url
                    for path in paths
                    if (url := self._signed_url(path, expires_in)) is not None
                }
        return {
            entry["path"]: entry["signedURL"]
            for entry in signed
            if entry["error"] is None
        }

    def all_stored(self, paths: Sequence[str]) -> bool:
        if not paths:
            return True
        with _unavailable():
            signed = self._signed_batch(paths, _PROBE_SECONDS)
        return signed is not None and all(entry["error"] is None for entry in signed)

    def _signed_batch(
        self, paths: Sequence[str], expires_in: int
    ) -> list[dict[str, Any]] | None:
        """The bucket's answer for the whole batch in one call, or None when
        it reports a missing object: the client cannot read that answer."""

        try:
            return self._bucket.create_signed_urls(list(paths), expires_in)
        except ValidationError:
            return None

    def _signed_url(self, path: str, expires_in: int) -> str | None:
        try:
            return self._bucket.create_signed_url(path, expires_in)["signedURL"]
        except StorageApiError as error:
            if str(error.status) == "404":
                return None
            raise


def _identity_prefix(space_id: str) -> str:
    return f"business/{UUID(space_id)}/identity/"


@contextmanager
def _unavailable() -> Iterator[None]:
    try:
        yield
    except (StorageApiError, httpx.HTTPError, OSError) as error:
        raise ProfileImageStorageUnavailable(type(error).__name__) from error
