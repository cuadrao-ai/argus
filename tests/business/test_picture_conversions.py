"""Pictures decode off the event loop, and no more than a fixed number at once."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, sleep
from typing import Any

import pytest
from argus.api.main import app
from argus.domain.business.workspace_images import (
    WorkspaceAsset,
    normalized_source,
    render,
)
from argus.domain.profile_images import images as image_rules
from argus.domain.profile_images.images import CENTERED_FILL, square_webp
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from httpx import ASGITransport, AsyncClient
from PIL import Image

from tests.business.test_business_api import BASE, Owner, alice  # noqa: F401
from tests.profile_images.pictures import png, webp

PHOTO = "/api/v1/me/photo"
DECODE_SECONDS = 1.0


@pytest.fixture(autouse=True)
def _no_apple_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    # The profile read checks the linked Apple identity in Postgres; in memory there is none.
    monkeypatch.setattr("argus.api.routers.profile._apple_identity", lambda *_: None)


class SlowDecode:
    """Pillow's ``Image.open``, held by ``hold`` first, counting decodes in flight."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, hold: Callable[[], Any]) -> None:
        self._open = Image.open
        self._hold = hold
        self._lock = threading.Lock()
        self.started = threading.Event()
        self.began = 0.0
        self.running = self.peak = self.finished = 0
        monkeypatch.setattr(Image, "open", self)

    def __call__(self, *args: Any, **kwargs: Any) -> Image.Image:
        with self._lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
            if not self.started.is_set():
                self.began = perf_counter()
                self.started.set()
        try:
            self._hold()
            return self._open(*args, **kwargs)
        finally:
            with self._lock:
                self.running -= 1
                self.finished += 1


def _identity(owner: Owner, space_id: str) -> str:
    uploaded = owner.client.post(
        f"{BASE}/spaces/{space_id}/appearance/assets",
        content=png(),
        headers={**owner.auth, "Content-Type": "image/png", "Idempotency-Key": "first"},
    )
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["asset_id"]


def _save(owner: Owner, kind: str) -> dict[str, Any]:
    """The one request that converts a picture, per picture route."""

    space_id = owner.scope().owner.space_id
    upload = {"Content-Type": "image/png", **owner.auth}
    if kind == "photo":
        return {"method": "PUT", "url": PHOTO, "content": png(), "headers": upload}
    if kind == "logo":
        return {"method": "PUT", "url": BASE + "/logo", "content": png(), "headers": upload}
    if kind == "identity":
        return {
            "method": "POST",
            "url": f"{BASE}/spaces/{space_id}/appearance/assets",
            "content": png(),
            "headers": {**upload, "Idempotency-Key": "second"},
        }
    asset_id = _identity(owner, space_id)
    return {
        "method": "PATCH",
        "url": f"{BASE}/spaces/{space_id}/profile",
        "json": {
            "expected_revision": 0,
            "appearance": {
                "kind": "image",
                "asset_id": asset_id,
                "crop": {"mode": "fit", "zoom": 1, "x": 0, "y": 0},
            },
        },
        "headers": {**owner.auth, "Idempotency-Key": "crop"},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["photo", "logo", "identity", "crop"])
async def test_a_slow_picture_decode_leaves_another_request_free(
    alice: Owner, monkeypatch: pytest.MonkeyPatch, kind: str  # noqa: F811
) -> None:
    save = _save(alice, kind)
    decode = SlowDecode(monkeypatch, lambda: sleep(DECODE_SECONDS))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://local.test"
    ) as client:
        saving = asyncio.create_task(client.request(**save))
        while not decode.started.is_set() and not saving.done():
            await asyncio.sleep(0.005)
        other = await client.get("/health")
        waited = perf_counter() - decode.began
        still_decoding = decode.finished == 0
        saved = await saving
    assert saved.status_code == 200, saved.text
    assert other.status_code == 200, other.text
    print(f"{kind}: another request answered {waited * 1000:.0f} ms into the decode")
    assert still_decoding, "another request waited for the picture decode to finish"
    assert waited < DECODE_SECONDS / 2


@pytest.mark.parametrize("second", ["identity", "logo", "photo"])
def test_a_person_uploads_one_picture_at_a_time_whichever_it_is(
    alice: Owner, monkeypatch: pytest.MonkeyPatch, second: str  # noqa: F811
) -> None:
    first, other = _save(alice, "identity"), _save(alice, second)
    release = threading.Event()
    decode = SlowDecode(monkeypatch, lambda: release.wait(10))
    with ThreadPoolExecutor(1) as people:
        saving = people.submit(alice.client.request, **first)
        try:
            assert decode.started.wait(10)
            refused = alice.client.request(**other)
        finally:
            release.set()
        assert saving.result(10).status_code == 200
    assert refused.status_code == 429, refused.text
    assert refused.json()["code"] == "too_many_requests"
    assert refused.headers["Retry-After"] == "2"
    assert decode.finished == 1
    assert alice.client.request(**other).status_code == 200


def test_picture_conversions_never_exceed_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    objects = InMemoryProfileImageObjects()
    source, width, height = normalized_source(webp(), "image/webp")
    asset = WorkspaceAsset(
        "asset", "space", hashlib.sha256(source).hexdigest(), width, height
    )
    objects.put(asset.source_path, source, "image/webp")
    conversions = [
        lambda: square_webp(png(), "image/png"),
        lambda: normalized_source(png(), "image/png"),
        lambda: render(objects, asset, CENTERED_FILL),
    ] * 2
    decode = SlowDecode(monkeypatch, lambda: sleep(0.2))
    with ThreadPoolExecutor(len(conversions)) as pool:
        for done in [pool.submit(convert) for convert in conversions]:
            done.result(timeout=10)
    assert decode.finished == len(conversions)
    assert decode.peak == image_rules.CONVERSIONS


def test_a_save_that_waits_past_the_limit_answers_the_retry_problem(
    alice: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    release = threading.Event()
    decode = SlowDecode(monkeypatch, lambda: release.wait(10))
    monkeypatch.setattr(image_rules, "CONVERSION_WAIT_SECONDS", 0.05)
    with ThreadPoolExecutor(image_rules.CONVERSIONS) as pool:
        held = [
            pool.submit(square_webp, png(), "image/png")
            for _ in range(image_rules.CONVERSIONS)
        ]
        while decode.running < image_rules.CONVERSIONS:
            sleep(0.005)
        refused = alice.client.put(
            PHOTO, content=png(), headers={**alice.auth, "Content-Type": "image/png"}
        )
        release.set()
        for done in held:
            done.result(timeout=10)
    assert refused.status_code == 503, refused.text
    assert refused.json()["code"] == "profile_image_storage_unavailable"
    assert decode.finished == image_rules.CONVERSIONS


@pytest.mark.asyncio
async def test_a_picture_never_converts_on_the_event_loop() -> None:
    with pytest.raises(RuntimeError):
        square_webp(png(), "image/png")
