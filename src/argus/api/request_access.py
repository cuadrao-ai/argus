"""One access line per completed HTTP request."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any

from loguru import logger

UNMATCHED_ROUTE = "unmatched"


def route_template(scope: dict[str, Any]) -> str:
    # The matched route template only. The raw path is caller data.
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    return UNMATCHED_ROUTE


def access_line(method: str, route: str, status: int, duration_ms: int) -> str:
    return (
        f"request method={method} route={route} "
        f"status={status} duration_ms={duration_ms}"
    )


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
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            duration_ms = max(0, int((perf_counter() - started) * 1000))
            # The line is the argument, so a route template's braces stay literal.
            logger.info(
                "{}",
                access_line(
                    str(scope.get("method", "")),
                    route_template(scope),
                    status,
                    duration_ms,
                ),
            )
