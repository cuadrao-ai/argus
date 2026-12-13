from __future__ import annotations

import atexit
from functools import lru_cache

from argus.domain.connection_budget import IDENTITY_STATEMENT_TIMEOUT_MS, budget_for
from argus.domain.db_timing import CappedReadPool


@lru_cache(maxsize=2)
def identity_pool_for_database_url(database_url: str) -> CappedReadPool:
    """The one pool every request's identity read borrows from."""
    if not database_url:
        raise RuntimeError("Identity reads require DATABASE_URL.")
    pool = CappedReadPool(
        database_url,
        budget_for(database_url).identity,
        statement_timeout_ms=IDENTITY_STATEMENT_TIMEOUT_MS,
    )
    atexit.register(pool.close)
    return pool
