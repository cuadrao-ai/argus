"""POST /feedback: the API is the one owner of what a submission may carry.
A key or value outside the accepted context is refused, never dropped."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from argus.api import state as api_state
from argus.api.account_access import AllowlistEntry
from argus.api.feedback_context import (
    MAX_FEEDBACK_CONTEXT_SERIALIZED_LENGTH,
    MAX_SEARCH_FEEDBACK_RECORDS,
    SEARCH_FEEDBACK_TOPICS,
)
from argus.api.main import app
from argus.api.routers import feedback as feedback_router
from argus.api.schemas import OnboardingState, User
from argus.domain.business.search import MAX_QUERY_LENGTH
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import QuotaExceededError, SupabaseGateway
from faker import Faker
from fastapi.testclient import TestClient

client = TestClient(app)
fake = Faker("es")

USER_ID = "00000000-0000-4000-8000-00000000fc01"


@dataclass(frozen=True)
class _Space:
    space_id: str


class _Access:
    """The Businesses the caller holds a live grant on."""

    def __init__(self, *space_ids: str) -> None:
        self.space_ids = space_ids
        self.asked: list[str] = []

    def spaces_for(self, person_id: str) -> tuple[_Space, ...]:
        self.asked.append(person_id)
        return tuple(_Space(space_id) for space_id in self.space_ids)


def _search_context(business: str, **changes: Any) -> dict[str, Any]:
    return {
        "business_id": business,
        "query": fake.word(),
        "scope": "transactions",
        "topic": "wrong_order",
        "records": [
            {"kind": "expenses", "id": fake.uuid4()},
            {"kind": "receipts", "id": fake.uuid4()},
        ],
        **changes,
    }


def _search(business: str, **changes: Any) -> dict[str, Any]:
    return {
        "type": "search",
        "message": fake.sentence(),
        "context": _search_context(business, **changes),
    }


@pytest.fixture(autouse=True)
def nothing_sent_yet() -> None:
    feedback_router._minute.reset()


@pytest.fixture
def business_id() -> str:
    return fake.uuid4()


@pytest.fixture
def notify(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    sent = MagicMock()
    monkeypatch.setattr("argus.api.routers.feedback.notify_feedback_submitted", sent)
    return sent


@pytest.fixture
def member(monkeypatch: pytest.MonkeyPatch, business_id: str) -> _Access:
    access = _Access(fake.uuid4(), business_id)
    monkeypatch.setattr("argus.api.routers.feedback.business_access", lambda: access)
    return access


def _saved_since(rows_before: int) -> list[dict[str, Any]]:
    return api_state.store.feedback[rows_before:]


def _profile() -> User:
    now = utcnow()
    return User(
        id=USER_ID,
        email=fake.email(),
        username=None,
        display_name=None,
        language="es-419",
        locale="es-419",
        is_admin=False,
        onboarding=OnboardingState(),
        created_at=now,
        updated_at=now,
    )


class _Counters:
    """The usage counters' rule: a period refuses once it holds its limit."""

    def __init__(self) -> None:
        self.used: Counter[tuple[str, str]] = Counter()

    def __call__(
        self, *, user_id: str, resource: str, limits: list[tuple[str, int]]
    ) -> None:
        for period, limit in limits:
            if self.used[(resource, period)] >= limit:
                raise QuotaExceededError(f"Quota exceeded for {resource} ({period})")
        for period, _ in limits:
            self.used[(resource, period)] += 1


@contextmanager
def _registered(counters: _Counters | None = None) -> Iterator[MagicMock]:
    gateway = MagicMock(spec=SupabaseGateway)
    profile = _profile()
    gateway.get_or_create_mock_user.return_value = profile
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    gateway.get_user.return_value = profile
    if counters is not None:
        gateway.check_and_increment_usage_limits.side_effect = counters
    with patch.object(api_state, "supabase_gateway", gateway):
        yield gateway


def test_search_feedback_saves_exactly_the_accepted_context(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    payload = _search(business_id)
    rows_before = len(api_state.store.feedback)

    response = client.post("/api/v1/feedback", json=payload)

    assert response.status_code == 200, response.text
    [row] = _saved_since(rows_before)
    assert row["type"] == "search"
    assert row["context"] == payload["context"]
    assert member.asked == [row["user_id"]], "membership is read for the caller"
    assert notify.call_args.kwargs["context"] == payload["context"]
    assert notify.call_args.kwargs["feedback_type"] == "search"


def test_every_approved_topic_id_is_accepted(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    assert SEARCH_FEEDBACK_TOPICS == (
        "helpful",
        "missing",
        "confusing",
        "wrong_order",
        "slow",
        "missing_feature",
        "not_working",
        "other",
    )
    for topic in SEARCH_FEEDBACK_TOPICS:
        response = client.post("/api/v1/feedback", json=_search(business_id, topic=topic))
        assert response.status_code == 200, (topic, response.text)


def test_an_unscoped_search_with_no_query_and_no_rows_is_accepted(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    payload = {
        "type": "search",
        "message": fake.sentence(),
        "context": {"business_id": business_id, "topic": "not_working"},
    }
    rows_before = len(api_state.store.feedback)

    response = client.post("/api/v1/feedback", json=payload)

    assert response.status_code == 200, response.text
    [row] = _saved_since(rows_before)
    assert row["context"] == {
        "business_id": business_id,
        "query": "",
        "topic": "not_working",
        "records": [],
    }


def test_sidebar_and_deletion_contexts_are_saved_as_sent(notify: MagicMock) -> None:
    rows_before = len(api_state.store.feedback)
    general = {
        "type": "general",
        "message": fake.sentence(),
        "context": {"surface": "sidebar", "tags": []},
    }
    deletion = {
        "type": "account_deletion_request",
        "message": "Private alpha account deletion requested.",
        "context": {"source": "profile_modal", "profile_language": "es-419"},
    }

    for payload in (general, deletion):
        assert client.post("/api/v1/feedback", json=payload).status_code == 200

    sidebar, ticket = _saved_since(rows_before)
    assert sidebar["context"] == {"surface": "sidebar", "tags": []}
    assert ticket["context"]["source"] == "profile_modal"
    assert ticket["context"]["request_user_id"] == ticket["user_id"]


_RNC = "131234567"

REFUSALS: dict[str, tuple[dict[str, Any], tuple[str, ...]]] = {
    "unknown general key": (
        {
            "type": "general",
            "message": "x",
            "context": {"surface": "sidebar", "email": "a@b.do"},
        },
        ("context", "email"),
    ),
    "retired conversation key": (
        {"type": "bug", "message": "x", "context": {"conversation_id": "c-1"}},
        ("context", "conversation_id"),
    ),
    "unknown deletion key": (
        {"type": "account_deletion_request", "message": "x", "context": {"note": "n"}},
        ("context", "note"),
    ),
    "unknown top-level key": (
        {"type": "general", "message": "x", "page": "/inicio"},
        ("page",),
    ),
    "tag that is not an id": (
        {"type": "general", "message": "x", "context": {"tags": ["Muy lento"]}},
        ("context", "tags", 0),
    ),
    "a context over 8192 bytes": (
        {"type": "general", "message": "x", "context": {"surface": "a" * 9000}},
        ("context",),
    ),
}

SEARCH_REFUSALS: dict[str, tuple[dict[str, Any], tuple[str | int, ...]]] = {
    "a title": ({"title": "Factura Ferretería Ochoa"}, ("context", "title")),
    "an amount on a record": (
        {
            "records": [
                {
                    "kind": "expenses",
                    "id": "4f1c2b8e-7d0a-4c3e-9b1f-2a6d5e8c7b90",
                    "amount": "1500.00",
                }
            ]
        },
        ("context", "records", 0, "amount"),
    ),
    "an RNC as a record id": (
        {"records": [{"kind": "accounts", "id": _RNC}]},
        ("context", "records", 0, "id"),
    ),
    "a name as a record kind": (
        {
            "records": [
                {"kind": "Ferretería Ochoa", "id": "4f1c2b8e-7d0a-4c3e-9b1f-2a6d5e8c7b90"}
            ]
        },
        ("context", "records", 0, "kind"),
    ),
    "a topic with no approved option": ({"topic": "angry"}, ("context", "topic")),
    "a query longer than search takes": (
        {"query": "a" * (MAX_QUERY_LENGTH + 1)},
        ("context", "query"),
    ),
    "one record over the cap": (
        {
            "records": [
                {"kind": "receipts", "id": fake.uuid4()}
                for _ in range(MAX_SEARCH_FEEDBACK_RECORDS + 1)
            ]
        },
        ("context", "records"),
    ),
    "no Business": ({"business_id": None}, ("context", "business_id")),
}


def _refused_at(response: Any, location: tuple[str | int, ...]) -> bool:
    body = response.json()
    if response.status_code != 422 or body["code"] != "validation_error":
        return False
    return any(
        tuple(error["loc"][-len(location) :]) == location
        for error in body["context"]["errors"]
    )


@pytest.mark.parametrize("name", list(REFUSALS))
def test_a_key_or_value_outside_the_accepted_context_is_refused(
    name: str, notify: MagicMock
) -> None:
    payload, location = REFUSALS[name]
    rows_before = len(api_state.store.feedback)

    response = client.post("/api/v1/feedback", json=payload)

    assert _refused_at(response, location), response.text
    assert _saved_since(rows_before) == []
    notify.assert_not_called()


@pytest.mark.parametrize("name", list(SEARCH_REFUSALS))
def test_search_context_carries_ids_only(
    name: str, member: _Access, business_id: str, notify: MagicMock
) -> None:
    changes, location = SEARCH_REFUSALS[name]
    rows_before = len(api_state.store.feedback)

    response = client.post("/api/v1/feedback", json=_search(business_id, **changes))

    assert _refused_at(response, location), response.text
    assert _saved_since(rows_before) == []
    notify.assert_not_called()


def test_search_details_stay_required(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    payload = {**_search(business_id), "message": ""}

    response = client.post("/api/v1/feedback", json=payload)

    assert _refused_at(response, ("message",)), response.text


def test_a_full_search_send_stays_well_under_the_size_cap() -> None:
    worst = {
        "business_id": fake.uuid4(),
        # A control character is escaped to six bytes, the most any one
        # character of the query can take once encoded.
        "query": "\x01" * MAX_QUERY_LENGTH,
        "scope": "s" * 32,
        "topic": max(SEARCH_FEEDBACK_TOPICS, key=len),
        "records": [
            {"kind": "k" * 32, "id": fake.uuid4()}
            for _ in range(MAX_SEARCH_FEEDBACK_RECORDS)
        ],
    }
    encoded = json.dumps(worst, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    assert len(encoded) < 0.75 * MAX_FEEDBACK_CONTEXT_SERIALIZED_LENGTH, len(encoded)


def test_a_business_the_caller_is_not_a_member_of_is_refused(
    monkeypatch: pytest.MonkeyPatch, business_id: str, notify: MagicMock
) -> None:
    access = _Access(fake.uuid4())
    monkeypatch.setattr("argus.api.routers.feedback.business_access", lambda: access)
    rows_before = len(api_state.store.feedback)

    with _registered() as gateway:
        response = client.post("/api/v1/feedback", json=_search(business_id))

        gateway.check_and_increment_usage_limits.assert_not_called()
        gateway.create_feedback.assert_not_called()
    assert response.status_code == 403
    assert response.json()["code"] == "business_grant_not_live"
    assert access.asked == [USER_ID]
    assert _saved_since(rows_before) == []
    notify.assert_not_called()


def test_sends_over_the_minutes_number_ask_no_store(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    with _registered() as gateway:
        answers = [
            client.post("/api/v1/feedback", json=_search(business_id)) for _ in range(12)
        ]

    assert [answer.status_code for answer in answers] == [200] * 5 + [429] * 7
    assert len(member.asked) == 5
    assert gateway.check_and_increment_usage_limits.call_count == 5
    assert gateway.create_feedback.call_count == 5
    last = answers[-1]
    assert (last.json()["code"], last.json()["title"], last.json()["detail"]) == (
        "too_many_requests",
        "Quota Exceeded",
        "Quota exceeded for feedback (hour)",
    )
    assert last.headers["Retry-After"] == "60"


def test_one_persons_minute_is_not_another_persons(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    with _registered() as gateway:
        for _ in range(6):
            refused = client.post("/api/v1/feedback", json=_search(business_id))
        other = _profile().model_copy(update={"id": fake.uuid4()})
        gateway.get_or_create_mock_user.return_value = other
        gateway.get_user.return_value = other
        answer = client.post("/api/v1/feedback", json=_search(business_id))

    assert (refused.status_code, answer.status_code) == (429, 200)


def test_feedback_is_limited_to_five_an_hour_without_blocking_account_deletion(
    member: _Access, business_id: str, notify: MagicMock
) -> None:
    counters = _Counters()
    sidebar = {
        "type": "general",
        "message": fake.sentence(),
        "context": {"surface": "sidebar"},
    }
    deletion = {
        "type": "account_deletion_request",
        "message": "Private alpha account deletion requested.",
    }

    with _registered(counters):
        sent = [
            client.post("/api/v1/feedback", json=payload).status_code
            for payload in (sidebar, _search(business_id)) * 3
        ]
        refused = client.post("/api/v1/feedback", json=sidebar)
        deletions = [
            client.post("/api/v1/feedback", json=deletion).status_code for _ in range(20)
        ]
        deletion_refused = client.post("/api/v1/feedback", json=deletion)

    assert sent == [200] * 5 + [429]
    assert refused.status_code == 429
    assert refused.json()["code"] == "too_many_requests"
    assert refused.headers["Retry-After"] == "60"
    assert (
        deletions == [200] * 20
    ), "feedback never spends the deletion fallback's allowance"
    assert deletion_refused.status_code == 429
    assert counters.used == {
        ("feedback", "day"): 5,
        ("feedback", "hour"): 5,
        ("account_deletion_requests", "day"): 20,
        ("account_deletion_requests", "hour"): 20,
    }


def test_feedback_is_limited_to_twenty_a_day(notify: MagicMock) -> None:
    counters = _Counters()
    counters.used[("feedback", "day")] = 20
    sidebar = {
        "type": "general",
        "message": fake.sentence(),
        "context": {"surface": "sidebar"},
    }

    with _registered(counters):
        response = client.post("/api/v1/feedback", json=sidebar)

    assert response.status_code == 429
    assert counters.used[("feedback", "hour")] == 0
