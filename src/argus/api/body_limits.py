"""How large a request body may be, and who words the answer to a larger one.

A route that takes a file or a signed delivery owns its number and passes it to
``body_limit``. Every other route takes ``JSON_BODY_BYTES``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as FrameworkHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

Endpoint = TypeVar("Endpoint", bound=Callable)

#: The largest body the contracts let the app send is a saved report view, about 300 KiB.
JSON_BODY_BYTES = 1024 * 1024
#: What travels beside a file: part headers, boundaries and form fields.
BODY_ALLOWANCE_BYTES = 64 * 1024
TOO_LARGE = "Content Too Large"


def body_limit(owner_bytes: int) -> int:
    """The framework's limit for a route whose content may have ``owner_bytes``."""

    return owner_bytes + BODY_ALLOWANCE_BYTES


async def read_body(
    request: Request, limit: int, refusal: Callable[[], HTTPException]
) -> bytes:
    """The raw body, or ``refusal`` once it passes ``limit`` or the framework's."""

    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                break
            body.extend(chunk)
        else:
            return bytes(body)
    except FrameworkHTTPException:
        pass
    raise refusal()


def refuse_declared(app: ASGIApp, limit: int) -> ASGIApp:
    """Refuse a declared length over ``limit`` before ``app`` runs. The framework
    refuses when the body is read, and a route that takes none would act first."""

    async def refusing(scope: Scope, receive: Receive, send: Send) -> None:
        try:
            declared = int(Headers(scope=scope).get("content-length", "0"))
        except ValueError:
            declared = 0
        if declared > limit:
            raise FrameworkHTTPException(
                413, TOO_LARGE, headers={"Cache-Control": "no-store"}
            )
        await app(scope, receive, send)

    return refusing


def refuses_with(
    refusal: Callable[[Request], HTTPException],
) -> Callable[[Endpoint], Endpoint]:
    """Word the refusal of an endpoint whose form the framework reads."""

    def mark(endpoint: Endpoint) -> Endpoint:
        endpoint.body_refusal = refusal  # type: ignore[attr-defined]
        return endpoint

    return mark


def own_refusal(
    request: Request, error: FrameworkHTTPException
) -> FrameworkHTTPException:
    if isinstance(error, HTTPException):
        return error
    refusal = getattr(request.scope.get("endpoint"), "body_refusal", None)
    return error if refusal is None else refusal(request)


def keep_answer(request: Request, response: JSONResponse) -> JSONResponse:
    """Hold an answer that the framework replaces with its own when the request
    declares a length over the limit. ``RequestIdMiddleware`` puts it back."""

    request.state.answer = response
    return response


def is_framework_refusal(message: Message) -> bool:
    """Whether a response starts the framework's own 413. Ours are never text."""

    return message["status"] == 413 and Headers(raw=message["headers"]).get(
        "content-type", ""
    ).startswith("text/plain")
