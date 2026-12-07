"""Retired Business routes cannot serve or mutate a saved transcript."""

from __future__ import annotations

from argus.api import state as api_state
from argus.api.schemas import Conversation

from tests.conversation_fixtures import seed_message
from tests.test_conversation_surfaces import ALICE, NOW, _as, _start_space, client

_ = client


def test_retired_routes_leave_the_saved_conversation_intact(client) -> None:
    space = _start_space(ALICE)
    store = api_state.store
    item = Conversation(id=store.new_id(), title="Ledger", surface="business", created_at=NOW, updated_at=NOW)
    store.conversations[item.id] = item
    store.conversation_spaces[item.id] = space
    store.conversation_owners[item.id] = ALICE
    row = seed_message(conversation_id=item.id, role="assistant", content="Hidden legacy prose",
                       metadata={"strategy_result": {"kind": "backtest"}})
    before = store.conversations[item.id].model_dump()
    path = f"/api/v1/conversations/{item.id}"
    for method, url in [
        ("GET", "/api/v1/history"), ("GET", "/api/v1/conversations"),
        ("POST", "/api/v1/conversations"), ("DELETE", "/api/v1/conversations"),
        ("GET", f"{path}/messages"), ("GET", f"{path}/activity"), ("PATCH", f"{path}/activity"),
        ("PATCH", path), ("DELETE", path),
    ]:
        response = client.request(method, url, headers=_as(ALICE))
        assert response.status_code == 404, (method, url, response.text)
        assert row.content not in response.text
        assert "strategy_result" not in response.text
    assert store.conversations[item.id].model_dump() == before
    assert store.messages[item.id] == [row]
