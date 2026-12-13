from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from argus.domain import identity_pool, supabase_gateway
from argus.domain.connection_budget import IDENTITY_STATEMENT_TIMEOUT_MS, budget_for
from faker import Faker

fake = Faker()
fake.seed_instance(2815)


@pytest.fixture
def database_url() -> str:
    return f"postgresql://{fake.hostname()}/{fake.word()}"


def test_identity_pool_takes_the_identity_budget_with_its_statement_cap(
    monkeypatch: pytest.MonkeyPatch, database_url: str
) -> None:
    captured: list[tuple[Any, ...]] = []

    class _Pool:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            captured.append((*args, kwargs))

        def close(self) -> None:
            return None

    identity_pool.identity_pool_for_database_url.cache_clear()
    monkeypatch.setattr(identity_pool, "CappedReadPool", _Pool)
    try:
        first = identity_pool.identity_pool_for_database_url(database_url)
        again = identity_pool.identity_pool_for_database_url(database_url)
    finally:
        identity_pool.identity_pool_for_database_url.cache_clear()

    assert again is first
    assert captured == [
        (
            database_url,
            budget_for(database_url).identity,
            {"statement_timeout_ms": IDENTITY_STATEMENT_TIMEOUT_MS},
        )
    ]


def test_identity_pool_refuses_a_missing_database_url() -> None:
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        identity_pool.identity_pool_for_database_url("")


def test_gateway_requires_a_database_url_and_holds_the_identity_pool(
    monkeypatch: pytest.MonkeyPatch, database_url: str
) -> None:
    monkeypatch.setenv("SUPABASE_URL", f"https://{fake.hostname()}")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", fake.pystr())
    monkeypatch.setenv("SUPABASE_ANON_KEY", fake.pystr())
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        supabase_gateway.SupabaseGateway.from_env()

    pool = MagicMock()
    pool_factory = MagicMock(return_value=pool)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(supabase_gateway, "create_client", MagicMock())
    monkeypatch.setattr(supabase_gateway, "identity_pool_for_database_url", pool_factory)

    gateway = supabase_gateway.SupabaseGateway.from_env()

    assert gateway.identity_pool is pool
    pool_factory.assert_called_once_with(database_url)
