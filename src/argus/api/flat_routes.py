from __future__ import annotations

from copy import copy

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

from argus.api.body_limits import refuse_declared


def add_routes(app: FastAPI, router: APIRouter, *, max_body_size: int) -> None:
    """Include ``router``, with each of its routes straight on the app.

    The framework keeps an included router as one entry and matches the path
    again at every level. Each route here is that router's own, carrying what
    the framework resolved for it: the full path, dependencies and handler.
    """
    app.include_router(router, max_body_size=max_body_size)
    included = app.router.routes.pop()
    for context in iter_route_contexts([included]):
        original = context.original_route
        if not isinstance(original, APIRoute):
            raise TypeError(f"unsupported route: {type(original).__name__}")
        route = copy(original)
        for name, own in vars(original).items():
            setattr(route, name, getattr(context, name, own))
        # A route that names its own size reads the body itself, after its own checks.
        if route.body_field is None and route.max_body_size == max_body_size:
            route.app = refuse_declared(route.app, max_body_size)
        app.router.routes.append(route)
