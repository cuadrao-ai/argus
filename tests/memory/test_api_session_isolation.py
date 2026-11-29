"""Requests without a registered session never reach the memory service."""

from __future__ import annotations

from inspect import getmembers, isfunction
from typing import cast

import pytest
from api_matrix import ENDPOINT_CALLS
from argus.api.personalization_memory import configure_memory_service
from argus.memory.service import MemoryService


class _ExplodingMemoryService:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"MemoryService.{name} must not be touched")


def _configure_exploding_service() -> None:
    configure_memory_service(cast(MemoryService, _ExplodingMemoryService()))


def test_endpoint_matrix_covers_every_service_operation() -> None:
    """Catches an endpoint or service method added without the other."""
    public_methods = {
        name
        for name, member in getmembers(MemoryService, predicate=isfunction)
        if not name.startswith("_")
    }
    covered = {call.operation for call in ENDPOINT_CALLS if call.operation is not None}
    assert covered == public_methods


@pytest.mark.parametrize("flag_value", ["true", "false"])
def test_old_anonymous_sessions_cannot_reach_memory(memory_api, monkeypatch, flag_value):
    monkeypatch.setenv("ARGUS_ENABLE_PERSONALIZATION_MEMORY", flag_value)
    _configure_exploding_service()

    for call in ENDPOINT_CALLS:
        response = memory_api.client.request(
            call.method, call.path, json=call.json, headers=memory_api.anonymous_headers,
        )
        assert response.status_code == 401, (call.operation, response.text)
        assert response.json()["code"] == "unauthorized"


def test_unauthenticated_requests_never_reach_the_memory_subsystem(
    memory_api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARGUS_ENABLE_PERSONALIZATION_MEMORY", "true")
    _configure_exploding_service()

    for call in ENDPOINT_CALLS:
        response = memory_api.client.request(call.method, call.path, json=call.json)
        assert response.status_code == 401, (call.operation, response.text)
