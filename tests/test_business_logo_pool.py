"""Slow picture requests leave the shared Business pool available to reads."""

import asyncio
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from io import BytesIO
from threading import BoundedSemaphore, Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.api.business import (
    BusinessContext,
    BusinessPerson,
    require_business_document_write,
    require_business_person,
)
from argus.api.dependencies import RequestIdMiddleware, current_user
from argus.api.documents import DocumentContext, require_document_context
from argus.api.profile_images import require_profile_images
from argus.api.routers import business, business_logo, profile
from argus.domain.business.authority import ActionError
from argus.domain.business.roles import BusinessRole
from argus.domain.business.scope import BusinessScope
from argus.domain.connection_budget import TRANSACTION
from argus.domain.owner_scope import BusinessSpace
from argus.domain.profile_images import ProfileImages, ProfileImageStorageUnavailable
from argus.domain.profile_images import business as logo_subject
from argus.domain.profile_images import person as photo_subject
from argus.domain.profile_images.images import MAX_BYTES, MAX_PIXELS
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.store import InMemoryProfileImageStore
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from PIL import Image
from psycopg_pool import PoolTimeout

from tests.profile_images.pictures import animated_webp, png

LOGO = "/business/logo"
PHOTO = "/api/v1/me/photo"


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, size: int = 1) -> None:
        self.slots = BoundedSemaphore(size)
        self.manager = True
        self.authorizations = 0
        self.space_id = str(uuid4())
        self.person_id = str(uuid4())
        self.grant = str(uuid4())
        connection = Mock()
        connection.transaction.side_effect = nullcontext
        self.connection = connection

        self.pool = Mock(connection=self.pooled_connection)

        def authorize(*args: object) -> Mock:
            self.authorizations += 1
            if not self.manager:
                raise ActionError("permission_denied", "business_permission_denied")
            return Mock()

        def granted(*args: object) -> Mock:
            return Mock(permissions={"manage"} if self.manager else {"read"})

        def check_grant(*args: object) -> Mock:
            with self.pool.connection():
                return granted(*args)

        monkeypatch.setattr("argus.domain.business.authority.authorize", authorize)
        monkeypatch.setattr(business_logo.PostgresAccessStore, "granted", granted)
        monkeypatch.setattr(business_logo, "business_access", lambda: Mock(granted=check_grant))
        self.objects = InMemoryProfileImageObjects()
        self.images = ProfileImages(InMemoryProfileImageStore(), self.objects)
        for module in (business_logo, profile):
            monkeypatch.setattr(module, "require_profile_images", lambda *a, **k: self.images)
        monkeypatch.setattr(business_logo, "_payload", lambda *a, **k: self.payload())
        monkeypatch.setattr(profile, "_choose_in_memory", lambda *a: None)
        monkeypatch.setattr(
            profile, "_me",
            lambda request, user: JSONResponse({"photo_url": self.images.url(photo_subject(user.id))}),
        )

        def read_space(*args: object) -> Mock:
            with self.pool.connection():
                return Mock(id=self.space_id)

        spaces = Mock(get=read_space)
        monkeypatch.setattr(business, "working_scope", lambda *a: self.scope(self.person_id))
        monkeypatch.setattr(business, "space_payload", lambda *a: self.payload())
        app = FastAPI()
        app.add_middleware(RequestIdMiddleware)
        app.state.financial_accounts_pool = self.pool

        def actor(request: Request) -> str:
            return request.headers.get("x-actor", self.person_id)

        def context(request: Request) -> BusinessContext:
            return BusinessContext(self.scope(actor(request)), Mock())

        def user(request: Request) -> Mock:
            return Mock(id=actor(request))

        def documents(request: Request) -> DocumentContext:
            return DocumentContext(Mock(), actor(request))

        app.dependency_overrides[require_document_context] = documents
        app.dependency_overrides[require_business_document_write] = context
        app.dependency_overrides[current_user] = user
        app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
            self.person_id, spaces
        )
        app.include_router(business_logo.router, prefix="/business")
        app.include_router(profile.router)
        app.add_api_route("/business/space", business.get_space, methods=["GET"])

        @app.exception_handler(PoolTimeout)
        async def exhausted(request: Request, error: PoolTimeout) -> JSONResponse:
            return JSONResponse({"error": str(error)}, status_code=503)

        self.app = app

    @contextmanager
    def pooled_connection(self) -> Iterator[Mock]:
        if not self.slots.acquire(timeout=0.25):
            raise PoolTimeout("Business pool exhausted")
        try:
            yield self.connection
        finally:
            self.slots.release()

    def scope(self, actor: str) -> BusinessScope:
        return BusinessScope(
            person_id=self.person_id, owner=BusinessSpace(self.space_id),
            actor_id=actor, grant_id=self.grant,
            business_role=BusinessRole.OWNER if self.manager else BusinessRole.EDITOR,
        )

    def payload(self) -> dict[str, str | None]:
        scope = self.scope(self.person_id)
        return {
            "id": self.space_id, "name": None,
            "logo_url": self.images.url(logo_subject(self.space_id)),
            "country": scope.country, "currency": scope.currency,
        }

    def client(self) -> AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://local.test",
            headers={"x-request-id": "synthetic"},
        )


@pytest.mark.asyncio
async def test_stalled_logo_uploads_leave_the_same_pool_available_to_business_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch, TRANSACTION.business.max_size)
    release = asyncio.Event()
    stalled = [asyncio.Event() for _ in range(TRANSACTION.business.max_size)]
    content = png()

    async def body(index: int):
        yield content[:8]
        stalled[index].set()
        await release.wait()
        yield content[8:]

    async with rig.client() as client:
        uploads = [
            asyncio.create_task(client.put(
                LOGO, content=body(index),
                headers={"content-type": "image/png", "x-actor": str(uuid4())},
            ))
            for index in range(TRANSACTION.business.max_size)
        ]
        try:
            await asyncio.wait_for(
                asyncio.gather(*(event.wait() for event in stalled)), timeout=3
            )
            read = await asyncio.wait_for(client.get("/business/space"), timeout=3)
            assert read.status_code == 200, read.text
            assert read.json() == rig.payload()
            assert not rig.objects.objects
            assert not rig.authorizations
        finally:
            release.set()
            results = await asyncio.wait_for(asyncio.gather(*uploads), timeout=4)

    assert all(result.status_code == 200 for result in results)
    assert rig.payload()["logo_url"]
    with ExitStack() as stack:
        for _ in range(TRANSACTION.business.max_size):
            stack.enter_context(rig.pool.connection())


@pytest.mark.asyncio
@pytest.mark.parametrize("during_conversion", ["read", "revoke"])
async def test_logo_converts_before_taking_the_write_transaction(
    monkeypatch: pytest.MonkeyPatch, during_conversion: str,
) -> None:
    from argus.domain.profile_images import service

    rig = Rig(monkeypatch)
    started, release = Event(), Event()
    convert = service.square_webp

    def blocked(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        started.set()
        assert release.wait(3)
        return convert(*args, **kwargs)

    monkeypatch.setattr(service, "square_webp", blocked)
    async with rig.client() as client:
        saving = asyncio.create_task(client.put(
            LOGO, content=png(), headers={"content-type": "image/png"},
        ))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            if during_conversion == "read":
                read = await asyncio.wait_for(client.get("/business/space"), 2)
                assert read.status_code == 200, read.text
                assert read.json()["logo_url"] is None
            else:
                rig.manager = False
        finally:
            release.set()
            result = await asyncio.wait_for(saving, 4)
        if during_conversion == "read":
            assert result.status_code == 200 and result.json()["logo_url"]
        else:
            assert result.status_code == 403, result.text
            assert result.json()["detail"]["code"] == "business_permission_denied"
            assert not rig.objects.objects
            assert rig.payload()["logo_url"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [(LOGO, PHOTO), (PHOTO, LOGO)])
async def test_one_person_has_one_picture_upload_slot_for_both_routes(
    monkeypatch: pytest.MonkeyPatch, first: str, second: str,
) -> None:
    rig = Rig(monkeypatch)
    started, release = asyncio.Event(), asyncio.Event()
    content = png()

    async def body():
        yield content[:8]
        started.set()
        await release.wait()
        yield content[8:]

    async with rig.client() as client:
        headers = {"content-type": "image/png"}
        saving = asyncio.create_task(client.put(first, content=body(), headers=headers))
        try:
            await asyncio.wait_for(started.wait(), 3)
            refused = await asyncio.wait_for(client.put(second, content=content, headers=headers), 3)
            assert refused.status_code == 429, refused.text
            assert refused.json()["detail"]["code"] == "too_many_requests"
            assert refused.headers["Retry-After"] == "2"
            # Another person is not in the first one's slot.
            other = await client.put(second, content=content, headers={
                **headers, "x-actor": str(uuid4()),
            })
            assert other.status_code == 200, other.text
        finally:
            release.set()
            saved = await asyncio.wait_for(saving, 4)
        assert saved.status_code == 200, saved.text
        assert (await client.put(second, content=content, headers=headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [LOGO, PHOTO])
@pytest.mark.parametrize("failure", ["invalid", "storage"])
async def test_picture_slot_is_returned_after_a_failed_upload(
    monkeypatch: pytest.MonkeyPatch, path: str, failure: str,
) -> None:
    rig = Rig(monkeypatch)
    put = rig.objects.put

    def unavailable(*args):  # noqa: ANN002, ANN202
        raise ProfileImageStorageUnavailable("unavailable")

    headers = {"content-type": "image/png"}
    async with rig.client() as client:
        if failure == "invalid":
            refused = await client.put(path, content=b"not a picture", headers=headers)
            assert refused.status_code == 422, refused.text
        else:
            monkeypatch.setattr(rig.objects, "put", unavailable)
            refused = await client.put(path, content=png(), headers=headers)
            assert refused.status_code == 503, refused.text
            monkeypatch.setattr(rig.objects, "put", put)
        saved = await client.put(path, content=png(), headers=headers)
        assert saved.status_code == 200, saved.text

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure,status,code",
    [
        ("denied", 403, "business_permission_denied"),
        ("oversized", 413, "image_too_large"),
        ("unsupported", 415, "image_media_type_unsupported"),
        ("undecodable", 422, "image_invalid"),
        ("too_small", 422, "image_invalid"),
        ("animated", 422, "image_invalid"),
        ("too_many_pixels", 422, "image_invalid"),
        ("service", 503, "profile_images_unavailable"),
        ("storage", 503, "profile_image_storage_unavailable"),
    ],
)
async def test_logo_refusals_keep_the_response_table(
    monkeypatch: pytest.MonkeyPatch, failure: str, status: int, code: str,
) -> None:
    rig = Rig(monkeypatch)
    content, media_type = png(), "image/png"
    if failure == "denied":
        rig.manager = False
    elif failure == "oversized":
        content = b" " * (MAX_BYTES + 1)
    elif failure == "unsupported":
        media_type = "application/pdf"
    elif failure == "undecodable":
        content = b"not a picture"
    elif failure == "too_small":
        content = png(40, 64)
    elif failure == "animated":
        content, media_type = animated_webp(), "image/webp"
    elif failure == "too_many_pixels":
        side = int(MAX_PIXELS**0.5) + 1
        output = BytesIO()
        Image.new("1", (side, side), 1).save(output, format="PNG")
        content = output.getvalue()
    elif failure == "service":
        monkeypatch.setattr("argus.api.profile_images._images", None)
        monkeypatch.setattr(business_logo, "require_profile_images", require_profile_images)
    else:
        def unavailable(*args):  # noqa: ANN002, ANN202
            raise ProfileImageStorageUnavailable("unavailable")

        monkeypatch.setattr(rig.objects, "put", unavailable)

    async with rig.client() as client:
        refused = await client.put(LOGO, content=content, headers={"content-type": media_type})
    assert refused.status_code == status, refused.text
    problem = refused.json()["detail"]
    assert problem["code"] == code
    if code == "image_invalid":
        assert problem["context"]["reason"] == failure
    assert not rig.objects.objects
    assert refused.headers["Cache-Control"] == "no-store"
    assert not rig.payload()["logo_url"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [LOGO, PHOTO])
async def test_picture_slot_is_returned_when_the_body_is_cancelled(
    monkeypatch: pytest.MonkeyPatch, path: str,
) -> None:
    rig = Rig(monkeypatch)
    started = asyncio.Event()

    async def body():
        yield b"picture"
        started.set()
        await asyncio.Event().wait()

    async with rig.client() as client:
        headers = {"content-type": "image/png"}
        saving = asyncio.create_task(client.put(path, content=body(), headers=headers))
        await asyncio.wait_for(started.wait(), 3)
        saving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await saving
        assert (await client.put(path, content=png(), headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_manage_is_proved_again_after_a_stalled_logo_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from argus.domain.profile_images import service

    rig = Rig(monkeypatch)
    started, release = asyncio.Event(), asyncio.Event()
    content = png()
    converted = Mock(wraps=service.square_webp)
    monkeypatch.setattr(service, "square_webp", converted)

    async def body():
        yield content[:8]
        started.set()
        await release.wait()
        yield content[8:]

    async with rig.client() as client:
        saving = asyncio.create_task(client.put(
            LOGO, content=body(), headers={"content-type": "image/png"},
        ))
        try:
            await asyncio.wait_for(started.wait(), 3)
            # The Business context resolved after the body must see the new role.
            rig.manager = False
        finally:
            release.set()
            refused = await asyncio.wait_for(saving, 4)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "business_permission_denied"
    assert not rig.objects.objects
    converted.assert_not_called()
