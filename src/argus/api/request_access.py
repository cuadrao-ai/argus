from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any

from fastapi import Request
from loguru import logger
from starlette.datastructures import MutableHeaders

from argus.api.server_timing import (
    request_timings,
    server_timing_header,
    spent_in_auth,
)
from argus.domain.db_timing import DB_STEPS, RequestTimings

UNMATCHED_ROUTE = "unmatched"
# The host asks every few seconds. Those lines bury every other request.
HEALTH_ROUTE = "/health"
_TIMING_EXCLUDED_ROUTES = frozenset({
    HEALTH_ROUTE,
    "/api/v1/auth/signup",
    "/api/v1/auth/signup/confirm",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
    "/api/v1/auth/access-requests",
})
_FOLLOW_KEY = "request_line_follow"


def route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    return UNMATCHED_ROUTE


def _timing(status: int, duration_ms: int, timings: RequestTimings) -> dict[str, int]:
    return {
        "status": status,
        "duration_ms": duration_ms,
        "auth_ms": int(spent_in_auth(timings.steps)),
        **{
            f"{step.replace('-', '_')}_ms": int(timings.steps.get(step, 0.0))
            for step in DB_STEPS
        },
        "db_queries": timings.statements,
    }


def _text(fields: dict[str, object]) -> str:
    return " ".join(f"{name}={value}" for name, value in fields.items())


def access_line(
    method: str, route: str, status: int, duration_ms: int, timings: RequestTimings
) -> str:
    fields = {"method": method, "route": route, **_timing(status, duration_ms, timings)}
    return f"request {_text(fields)}"


def follow_request_line(request: Request, event: str, **fields: object) -> None:
    """Log ``event`` with ``fields`` once the request ends, right after its
    request line and with the same time split. The message repeats every
    field, since the host shows only the message."""
    setattr(request.state, _FOLLOW_KEY, (event, fields))


# uvicorn logs (client, method, full path, HTTP version, status).
_SERVER_LINE_PATH = 2


class _PathOnlyAccessLine(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not (
            isinstance(args, tuple)
            and len(args) > _SERVER_LINE_PATH
            and isinstance(args[_SERVER_LINE_PATH], str)
        ):
            return True
        path = args[_SERVER_LINE_PATH].partition("?")[0]
        record.args = (*args[:_SERVER_LINE_PATH], path, *args[_SERVER_LINE_PATH + 1 :])
        return path != HEALTH_ROUTE


_server_access_log = logging.getLogger("uvicorn.access")
if not any(isinstance(f, _PathOnlyAccessLine) for f in _server_access_log.filters):
    _server_access_log.addFilter(_PathOnlyAccessLine())


class RequestAccessLogMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = perf_counter()
        status = 500

        async def send_with_status(message: dict[str, Any]) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                if (
                    route_template(scope) not in _TIMING_EXCLUDED_ROUTES
                    and scope.get("path") not in _TIMING_EXCLUDED_ROUTES
                ):
                    until_headers_ms = (perf_counter() - started) * 1000
                    MutableHeaders(scope=message).append(
                        "Server-Timing",
                        server_timing_header(
                            timings.steps, until_headers_ms, steps=status not in (401, 403)
                        ),
                    )
            await send(message)

        with request_timings(scope) as timings:
            try:
                await self.app(scope, receive, send_with_status)
            finally:
                route = route_template(scope)
                if route != HEALTH_ROUTE:
                    duration_ms = max(0, int((perf_counter() - started) * 1000))
                    logger.info(
                        access_line(
                            str(scope.get("method", "")), route, status, duration_ms, timings
                        )
                    )
                    follow = scope.get("state", {}).get(_FOLLOW_KEY)
                    if follow is not None:
                        event, named = follow
                        fields = {**named, **_timing(status, duration_ms, timings)}
                        logger.bind(**fields).info(f"{event} {_text(fields)}")
