from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any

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


def route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    return UNMATCHED_ROUTE


def access_line(
    method: str, route: str, status: int, duration_ms: int, timings: RequestTimings
) -> str:
    database = " ".join(
        f"{step.replace('-', '_')}_ms={int(timings.steps.get(step, 0.0))}"
        for step in DB_STEPS
    )
    return (
        f"request method={method} route={route} "
        f"status={status} duration_ms={duration_ms} "
        f"auth_ms={int(spent_in_auth(timings.steps))} "
        f"{database} db_queries={timings.statements}"
    )


class _DropHealthChecks(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (
            isinstance(args, tuple)
            and len(args) >= 3
            and isinstance(args[2], str)
            and args[2].partition("?")[0] == HEALTH_ROUTE
        )


_server_access_log = logging.getLogger("uvicorn.access")
if not any(isinstance(f, _DropHealthChecks) for f in _server_access_log.filters):
    _server_access_log.addFilter(_DropHealthChecks())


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
                if route_template(scope) != HEALTH_ROUTE:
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
