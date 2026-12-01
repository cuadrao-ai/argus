from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter
from typing import Any

from fastapi import Request

AUTH = "auth"
AUTH_RENEW = "auth-renew"
AUTH_USER = "auth-user"
AUTH_SESSION = "auth-session"
AUTH_ALLOWLIST = "auth-allowlist"
AUTH_PROFILE = "auth-profile"
AUTH_STEPS = (AUTH_RENEW, AUTH_USER, AUTH_SESSION, AUTH_ALLOWLIST, AUTH_PROFILE)
APP = "app"
_STATE_KEY = "server_timings"

# Milliseconds one request spent in each named step.
Timings = dict[str, float]


def start_timings(scope: dict[str, Any]) -> Timings:
    timings: Timings = {}
    scope.setdefault("state", {})[_STATE_KEY] = timings
    return timings


@contextmanager
def timed(request: Request, name: str) -> Iterator[None]:
    timings = getattr(request.state, _STATE_KEY, None)
    started = perf_counter()
    try:
        yield
    finally:
        if isinstance(timings, dict):
            spent = (perf_counter() - started) * 1000
            timings[name] = timings.get(name, 0.0) + spent


def spent_in_auth(timings: Timings) -> float:
    return timings.get(AUTH, 0.0)


def server_timing_header(timings: Timings, until_headers_ms: float, *, steps: bool = True) -> str:
    """``steps=False`` keeps only the totals, so a refused sign-in does not show how far its check got."""
    auth = spent_in_auth(timings)
    entries = {AUTH: auth, **(timings if steps else {}), APP: max(0.0, until_headers_ms - auth)}
    return ", ".join(f"{name};dur={spent:.1f}" for name, spent in entries.items())
