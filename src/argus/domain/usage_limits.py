from __future__ import annotations

import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from loguru import logger

from argus.domain.brand import BRAND_NAME


class QuotaExceededError(Exception):
    pass


USAGE_COUNTER_LOCK = threading.Lock()

REGISTERED_COMPUTE_CEILING_RESOURCE = "account_compute_turns"
# Signed-in chat: 200 bounds worst-case spend at roughly $50/user/day.
# Honest heavy users can hit it. Env-overridable without a deploy.
_REGISTERED_DAILY_TURN_CEILING_DEFAULT = 200
_REGISTERED_DAILY_RESEARCH_CEILING_DEFAULT = 15
REGISTERED_DAILY_TURN_CEILING_ENV = "CUADRAO_REGISTERED_DAILY_TURN_CEILING"
REGISTERED_DAILY_RESEARCH_CEILING_ENV = "ARGUS_REGISTERED_DAILY_RESEARCH_CEILING"
COMPUTE_TURN_CEILING_DETAIL = "Too many conversation turns today."
COMPUTE_CLAIM_UNAVAILABLE_DETAIL = (
    f"{BRAND_NAME} could not start this turn. Please try again."
)
COMPUTE_CLAIM_UNAVAILABLE_RETRY_AFTER_SECONDS = 15


# Postgres ``integer`` max. A typo like 3000000000 overflows the claim
# RPC and turns every signed-in request into a 503.
POSTGRES_INTEGER_MAX = 2**31 - 1
_INVALID_POSITIVE_INT_ENV_WARNED: set[str] = set()


def reset_positive_int_env_warnings_for_tests() -> None:
    _INVALID_POSITIVE_INT_ENV_WARNED.clear()


def positive_int_env(name: str, default: int) -> int:
    """Blank, invalid, non-positive, or overflow values keep the default.

    Overflow is the same class of unusable env as garbage: fall back with
    one warning per process so a typo cannot take the API down or flood
    logs on every claim. Registered chat, registered
    research, and the two global ceilings share this helper.
    """
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
    except ValueError:
        _warn_invalid_positive_int_env(name, raw, default)
        return default
    if parsed < 1 or parsed > POSTGRES_INTEGER_MAX:
        _warn_invalid_positive_int_env(name, raw, default)
        return default
    return parsed


def _warn_invalid_positive_int_env(name: str, raw: str, default: int) -> None:
    if name in _INVALID_POSITIVE_INT_ENV_WARNED:
        return
    _INVALID_POSITIVE_INT_ENV_WARNED.add(name)
    logger.warning(
        "Invalid usage-limit env; using the code-owned default",
        name=name,
        value=raw,
        default=default,
    )


def registered_daily_turn_ceiling() -> int:
    return positive_int_env(
        REGISTERED_DAILY_TURN_CEILING_ENV,
        _REGISTERED_DAILY_TURN_CEILING_DEFAULT,
    )


def registered_daily_research_ceiling() -> int:
    return positive_int_env(
        REGISTERED_DAILY_RESEARCH_CEILING_ENV,
        _REGISTERED_DAILY_RESEARCH_CEILING_DEFAULT,
    )


def registered_compute_ceiling_limits() -> list[tuple[str, int]]:
    return [("day", registered_daily_turn_ceiling())]


def registered_research_limits() -> list[tuple[str, int]]:
    return [("day", registered_daily_research_ceiling())]

# Circuit breaker, not a budget: the only bound that holds when someone rotates
# identity faster than any per-visitor limit can see. Sized so no honest day
# reaches it. Env-overridable because a circuit breaker is worth nothing if
# resetting it needs a deploy.
_GLOBAL_DISCOVERY_DAILY_CEILING_DEFAULT = 500
# Also a uuid: usage_counters.user_id is uuid-typed, so the global bucket
# needs a storable subject like every other counter row.
GLOBAL_DISCOVERY_CEILING_SUBJECT = "00000000-0000-4000-8000-000000000d15"


def global_discovery_daily_ceiling() -> int:
    return positive_int_env(
        "ARGUS_DISCOVERY_GLOBAL_DAILY_CEILING",
        _GLOBAL_DISCOVERY_DAILY_CEILING_DEFAULT,
    )


# The research rail rides the default question path, not an opt-in surface, so
# its circuit breaker is sized for ordinary conversation volume rather than
# the discovery ceiling's opt-in profile (spec 2026-08-07 section 9). Still a
# breaker, not a budget: no honest day should reach it.
_GLOBAL_RESEARCH_DAILY_CEILING_DEFAULT = 5000
GLOBAL_RESEARCH_CEILING_SUBJECT = "00000000-0000-4000-8000-000000000d16"


def global_research_daily_ceiling() -> int:
    return positive_int_env(
        "ARGUS_RESEARCH_GLOBAL_DAILY_CEILING",
        _GLOBAL_RESEARCH_DAILY_CEILING_DEFAULT,
    )


@dataclass(frozen=True)
class UsageMeter:
    """One counter and the windows one account kind is bounded by on it.

    Empty ``limits`` means no account window bounds the class; only a shared
    ceiling does, and that is a circuit breaker rather than an allowance.
    """

    resource: str
    limits: list[tuple[str, int]]


@dataclass(frozen=True)
class AllowanceWindow:
    period: str
    limit: int
    period_start: datetime
    period_end: datetime


AllowanceWindowInput = AllowanceWindow | tuple[str, int] | Mapping[str, object]


def normalize_allowance_windows(
    limits: Sequence[AllowanceWindowInput],
    *,
    at: datetime,
) -> list[AllowanceWindow]:
    """Resolve tuple and policy-dict inputs to one in-process window shape."""
    normalized: list[AllowanceWindow] = []
    for item in limits:
        if isinstance(item, AllowanceWindow):
            normalized.append(item)
            continue
        if isinstance(item, tuple):
            if len(item) != 2:
                raise ValueError("Allowance tuple must contain period and limit.")
            period, limit = item
            start, end = align_usage_period(at, period)
        elif isinstance(item, Mapping):
            period = item.get("period")
            limit = item.get("limit")
            if not isinstance(period, str):
                raise ValueError("Allowance period must be a string.")
            start, end = align_usage_period(at, period)
        else:
            raise ValueError("Unsupported allowance window.")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("Allowance limit must be a positive integer.")
        if end <= start:
            raise ValueError("Allowance period_end must be after period_start.")
        normalized.append(
            AllowanceWindow(
                period=period,
                limit=limit,
                period_start=start,
                period_end=end,
            )
        )
    return normalized


def settle_memory_usage(
    counters: dict[tuple[str, str, str], dict[str, Any]],
    *,
    user_id: str,
    resource: str,
    limits: Sequence[AllowanceWindowInput],
    at: datetime | None = None,
) -> None:
    """In-memory twin of the database-owned settlement charge."""
    now = at or datetime.now(timezone.utc)
    for window in normalize_allowance_windows(limits, at=now):
        key = (user_id, resource, window.period)
        row = counters.get(key)
        if row is None or row.get("period_start") != window.period_start:
            counters[key] = {
                "period_start": window.period_start,
                "period_end": window.period_end,
                "used_count": 1,
                "limit_count": window.limit,
            }
        else:
            row["used_count"] = int(row.get("used_count", 0)) + 1
            row["limit_count"] = window.limit


def read_memory_usage(
    counters: dict[tuple[str, str, str], dict[str, Any]],
    *,
    user_id: str,
    resource: str,
    period: str,
    at: datetime | None = None,
    period_start: datetime | None = None,
) -> dict[str, Any] | None:
    now = at or datetime.now(timezone.utc)
    start = period_start
    if start is None:
        start, _ = align_usage_period(now, period)
    row = counters.get((user_id, resource, period))
    if row is None or row.get("period_start") != start:
        return None
    return dict(row)


class UsageLimitGateway(Protocol):
    client: Any


def align_usage_period(dt: datetime, period: str) -> tuple[datetime, datetime]:
    if period == "minute":
        start = dt.replace(second=0, microsecond=0)
        end = start + timedelta(minutes=1)
    elif period == "hour":
        start = dt.replace(minute=0, second=0, microsecond=0)
        end = start + timedelta(hours=1)
    elif period == "day":
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    else:
        raise ValueError(f"Unsupported calendar allowance period {period!r}.")
    return start, end


def check_usage_limits(
    self: UsageLimitGateway,
    *,
    user_id: str,
    resource: str,
    limits: list[tuple[str, int]],
) -> None:
    """Reject exhausted limits without creating or incrementing counters."""
    if not limits:
        return
    now = datetime.now(timezone.utc)
    with USAGE_COUNTER_LOCK:
        for period, limit_count in limits:
            start, _ = align_usage_period(now, period)
            response = (
                self.client.table("usage_counters")
                .select("used_count")
                .eq("user_id", user_id)
                .eq("resource", resource)
                .eq("period", period)
                .eq("period_start", start.isoformat())
                .limit(1)
                .execute()
            )
            rows = getattr(response, "data", None) or []
            row = rows[0] if isinstance(rows, list) and rows else None
            current_used = int(row.get("used_count", 0)) if row else 0
            if current_used >= limit_count:
                raise QuotaExceededError(f"Quota exceeded for {resource} ({period})")
