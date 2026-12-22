"""Every API route sits straight on the app, and is the route the framework
resolves through the nested routers it was declared on."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.api.body_limits import JSON_BODY_BYTES
from argus.api.business import require_business_surface
from argus.api.flat_routes import add_routes
from argus.api.main import API_ROUTERS, app
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.routing import Route

from tests.test_request_id_middleware import Watched, answered, watched  # noqa: F401

RESOLVED = (
    "path",
    "methods",
    "name",
    "endpoint",
    "tags",
    "dependencies",
    "status_code",
    "response_model",
    "response_class",
    "responses",
    "deprecated",
    "include_in_schema",
    "openapi_extra",
    "operation_id",
    "unique_id",
    "strict_content_type",
    "max_body_size",
)


def _nested() -> FastAPI:
    nested = FastAPI()
    for router in API_ROUTERS:
        nested.include_router(router, max_body_size=JSON_BODY_BYTES)
    return nested


def _described(route) -> dict[str, object]:  # noqa: ANN001
    return {
        "class": type(getattr(route, "original_route", route)),
        "reads": [field.name for field in _inputs(route.dependant)],
        **{name: getattr(route, name) for name in RESOLVED},
    }


def _inputs(dependant):  # noqa: ANN001, ANN202
    for kind in ("path", "query", "header", "cookie", "body"):
        yield from getattr(dependant, f"{kind}_params")
    for child in dependant.dependencies:
        yield from _inputs(child)


def test_every_route_is_the_one_the_framework_resolves_in_the_same_order() -> None:
    nested = [
        _described(context)
        for context in iter_route_contexts(_nested().routes)
        if isinstance(context.original_route, APIRoute)
    ]
    flat = [
        _described(route)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path != "/health"
    ]
    assert len(flat) > 100
    assert flat == nested


def test_only_the_health_check_and_the_framework_pages_skip_the_helper() -> None:
    skipped = [
        getattr(route, "path", route)
        for route in app.routes
        if getattr(route, "max_body_size", None) is None
    ]
    pages = ["/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"]
    assert skipped == [*pages, "/health"]


def test_a_failure_is_logged_and_captured_under_the_full_route(
    monkeypatch: pytest.MonkeyPatch,
    watched: Watched,  # noqa: F811
) -> None:
    def fail() -> None:
        raise RuntimeError("kaput")

    monkeypatch.setitem(app.dependency_overrides, require_business_surface, fail)
    path = "/api/v1/business/drafts/{draft_id}/current-note"
    answer = answered(app, "PUT", path.replace("{draft_id}", str(uuid4())))
    assert answer.status == 500
    assert watched.access == [f"request method=PUT route={path} status=500"]
    [(error, named)] = watched.captured
    assert (error, named["route"]) == ("RuntimeError", path)


def test_no_router_sets_form_limits_that_only_a_nested_match_would_apply() -> None:
    def routers(routes):  # noqa: ANN001, ANN202
        for route in routes:
            if (router := getattr(route, "original_router", None)) is not None:
                yield router
                yield from routers(router.routes)

    found = [*API_ROUTERS, *routers(r for top in API_ROUTERS for r in top.routes)]
    assert len(found) > 20
    assert [router for router in found if router.form_limits] == []


class _Tagged(APIRoute):
    def get_route_handler(self):  # noqa: ANN201
        original = super().get_route_handler()

        async def handler(request: Request):  # noqa: ANN202
            response = await original(request)
            response.headers["x-route-class"] = "tagged"
            return response

        return handler


@pytest.fixture
def client() -> TestClient:
    def person() -> str:
        return "real"

    leaf = APIRouter(prefix="/leaf", route_class=_Tagged)

    @leaf.post("/{name}", status_code=201)
    async def save(name: str, request: Request, who: str = Depends(person)) -> dict:  # noqa: B008
        body = await request.body()
        route = request.scope["route"].path
        return {"name": name, "who": who, "size": len(body), "route": route}

    @leaf.post("/{name}/large", max_body_size=20)
    async def save_large(name: str, request: Request) -> int:
        return len(await request.body())

    middle = APIRouter(prefix="/middle")
    middle.include_router(leaf)
    outer = APIRouter(prefix="/outer")
    outer.include_router(middle)
    api = FastAPI()
    add_routes(api, outer, max_body_size=10)
    api.dependency_overrides[person] = lambda: "stand-in"
    return TestClient(api)


def test_a_route_keeps_its_path_class_overrides_and_limit(client: TestClient) -> None:
    saved = client.post("/outer/middle/leaf/ana", content=b"0123456789")
    assert (saved.status_code, saved.headers["x-route-class"]) == (201, "tagged")
    assert saved.json() == {
        "name": "ana",
        "who": "stand-in",
        "size": 10,
        "route": "/outer/middle/leaf/{name}",
    }
    assert client.get("/outer/middle/leaf/ana").status_code == 405
    assert client.post("/outer/middle/ana").status_code == 404


@pytest.mark.parametrize(
    ("path", "size", "status"),
    [("ana", 10, 201), ("ana", 11, 413), ("ana/large", 20, 200), ("ana/large", 21, 413)],
)
def test_the_nearest_size_limit_wins(
    client: TestClient, path: str, size: int, status: int
) -> None:
    answer = client.post(f"/outer/middle/leaf/{path}", content=b"0" * size)
    assert answer.status_code == status


def test_a_route_the_helper_cannot_carry_is_refused() -> None:
    router = APIRouter(prefix="/plain", routes=[Route("/page", lambda request: None)])
    with pytest.raises(TypeError, match="unsupported route"):
        add_routes(FastAPI(), router, max_body_size=10)
