from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from argus.api.schemas import ConversationActivity
from argus.domain.conversation_activity import (
    ActivityReadState,
    ActivitySource,
    Boundary,
    CursorShapeError,
    decode_attention_cursor,
    encode_attention_cursor,
    project_conversation_activity,
)
from faker import Faker

fake = Faker()
Faker.seed(20260801)


def _moment() -> datetime:
    return fake.date_time(tzinfo=timezone.utc)


def _source(
    *,
    conversation_id: str,
    source_kind: str = "chat_turn",
    status: str = "completed",
    occurred_at: datetime | None = None,
    stage_outcome: str | None = None,
    result_hydrateable: bool = False,
) -> ActivitySource:
    return ActivitySource(
        conversation_id=conversation_id,
        source_kind=source_kind,
        source_id=fake.uuid4(),
        status=status,
        occurred_at=occurred_at or _moment(),
        stage_outcome=stage_outcome,
        result_hydrateable=result_hydrateable,
    )


@pytest.mark.parametrize(
    ("source_kind", "status", "result_hydrateable", "expected"),
    [
        ("chat_turn", "accepted", False, "queued"),
        ("chat_turn", "running", False, "running"),
        ("backtest_job", "queued", False, "queued"),
        ("backtest_job", "running", False, "running"),
        ("backtest_job", "succeeded", False, "checking"),
    ],
)
def test_projects_operation_from_canonical_source_status(
    source_kind: str,
    status: str,
    result_hydrateable: bool,
    expected: str,
) -> None:
    conversation_id = fake.uuid4()
    source = _source(
        conversation_id=conversation_id,
        source_kind=source_kind,
        status=status,
        result_hydrateable=result_hydrateable,
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[source],
        read_state=None,
    )

    assert isinstance(activity, ConversationActivity)
    assert activity.operation.status == expected
    assert activity.operation.kind == source_kind
    assert activity.operation.updated_at == source.occurred_at


def test_operation_precedence_beats_recency() -> None:
    conversation_id = fake.uuid4()
    now = _moment()
    sources = [
        _source(
            conversation_id=conversation_id,
            source_kind="chat_turn",
            status="running",
            occurred_at=now,
        ),
        _source(
            conversation_id=conversation_id,
            source_kind="backtest_job",
            status="queued",
            occurred_at=now + timedelta(minutes=2),
        ),
        _source(
            conversation_id=conversation_id,
            source_kind="backtest_job",
            status="succeeded",
            occurred_at=now + timedelta(minutes=3),
        ),
    ]

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=sources,
        read_state=None,
    )

    assert activity.operation.status == "running"
    assert activity.operation.kind == "chat_turn"
    assert activity.operation.updated_at == now


def test_operation_ties_use_newest_then_backtest_job() -> None:
    conversation_id = fake.uuid4()
    now = _moment()
    older_job = _source(
        conversation_id=conversation_id,
        source_kind="backtest_job",
        status="running",
        occurred_at=now,
    )
    newest_turn = _source(
        conversation_id=conversation_id,
        source_kind="chat_turn",
        status="running",
        occurred_at=now + timedelta(seconds=1),
    )
    newest_job = _source(
        conversation_id=conversation_id,
        source_kind="backtest_job",
        status="running",
        occurred_at=newest_turn.occurred_at,
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[older_job, newest_turn, newest_job],
        read_state=None,
    )

    assert activity.operation.status == "running"
    assert activity.operation.kind == "backtest_job"
    assert activity.operation.updated_at == newest_job.occurred_at


@pytest.mark.parametrize(
    ("source_kind", "status", "stage_outcome", "hydrateable", "expected"),
    [
        ("chat_turn", "completed", None, False, "new_activity"),
        ("chat_turn", "completed", "await_user_reply", False, "needs_input"),
        (
            "chat_turn",
            "completed",
            "needs_clarification",
            False,
            "needs_input",
        ),
        ("chat_turn", "completed", "await_approval", False, "needs_input"),
        (
            "chat_turn",
            "recoverable_failed",
            None,
            False,
            "needs_attention",
        ),
        ("chat_turn", "abandoned", None, False, "needs_attention"),
        ("backtest_job", "succeeded", None, True, "new_activity"),
        ("backtest_job", "failed", None, False, "needs_attention"),
        ("backtest_job", "canceled", None, False, "needs_attention"),
        ("backtest_job", "expired", None, False, "needs_attention"),
    ],
)
def test_projects_latest_unread_terminal_attention(
    source_kind: str,
    status: str,
    stage_outcome: str | None,
    hydrateable: bool,
    expected: str,
) -> None:
    conversation_id = fake.uuid4()
    source = _source(
        conversation_id=conversation_id,
        source_kind=source_kind,
        status=status,
        stage_outcome=stage_outcome,
        result_hydrateable=hydrateable,
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[source],
        read_state=None,
    )

    assert activity.attention.status == expected
    assert activity.attention.cursor == encode_attention_cursor(source.boundary)


def test_reconciled_turn_uses_typed_outcome() -> None:
    conversation_id = fake.uuid4()
    failure = _source(
        conversation_id=conversation_id,
        status="reconciled:recoverable_failed",
    )
    completion = _source(
        conversation_id=conversation_id,
        status="reconciled:completed",
        occurred_at=failure.occurred_at + timedelta(seconds=1),
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[failure, completion],
        read_state=None,
    )

    assert activity.attention.status == "new_activity"
    assert activity.attention.cursor == encode_attention_cursor(completion.boundary)


def test_unhydrateable_succeeded_job_stays_checking_and_not_ready() -> None:
    conversation_id = fake.uuid4()
    source = _source(
        conversation_id=conversation_id,
        source_kind="backtest_job",
        status="succeeded",
        result_hydrateable=False,
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[source],
        read_state=None,
    )

    assert activity.operation.status == "checking"
    assert activity.attention.status == "none"
    assert activity.attention.cursor is None


def test_read_through_boundary_hides_only_consumed_terminal_activity() -> None:
    conversation_id = fake.uuid4()
    now = _moment()
    consumed = _source(conversation_id=conversation_id, occurred_at=now)
    newer = _source(
        conversation_id=conversation_id,
        occurred_at=now + timedelta(seconds=1),
        stage_outcome="await_user_reply",
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[consumed, newer],
        read_state=ActivityReadState(read_through=consumed.boundary),
    )

    assert activity.attention.status == "needs_input"
    assert activity.attention.cursor == encode_attention_cursor(newer.boundary)


def test_manual_unread_is_independent_of_read_through() -> None:
    conversation_id = fake.uuid4()
    source = _source(conversation_id=conversation_id)

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[source],
        read_state=ActivityReadState(
            read_through=source.boundary,
            manual_unread_at=source.occurred_at + timedelta(seconds=1),
        ),
    )

    assert activity.attention.status == "manual_unread"
    assert activity.attention.cursor == encode_attention_cursor(source.boundary)


def test_new_terminal_state_wins_over_manual_unread() -> None:
    conversation_id = fake.uuid4()
    now = _moment()
    consumed = _source(conversation_id=conversation_id, occurred_at=now)
    failure = _source(
        conversation_id=conversation_id,
        status="recoverable_failed",
        occurred_at=now + timedelta(seconds=2),
    )

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[consumed, failure],
        read_state=ActivityReadState(
            read_through=consumed.boundary,
            manual_unread_at=now + timedelta(seconds=1),
        ),
    )

    assert activity.attention.status == "needs_attention"
    assert activity.attention.cursor == encode_attention_cursor(failure.boundary)


def test_projection_isolated_by_conversation() -> None:
    conversation_id = fake.uuid4()
    other_conversation_id = fake.uuid4()

    activity = project_conversation_activity(
        conversation_id=conversation_id,
        sources=[
            _source(
                conversation_id=other_conversation_id,
                source_kind="backtest_job",
                status="running",
            )
        ],
        read_state=None,
    )

    assert activity.operation.status == "idle"
    assert activity.operation.kind is None
    assert activity.operation.updated_at is None
    assert activity.attention.status == "none"
    assert activity.attention.cursor is None


def test_boundary_order_is_time_then_kind_then_source_id() -> None:
    occurred_at = _moment()
    chat_id = "00000000-0000-0000-0000-000000000002"
    job_id = "00000000-0000-0000-0000-000000000001"
    chat = Boundary("chat_turn", chat_id, occurred_at)
    job = Boundary("backtest_job", job_id, occurred_at)

    assert chat < job

    later_chat = Boundary(
        "chat_turn",
        "00000000-0000-0000-0000-000000000001",
        occurred_at + timedelta(microseconds=1),
    )
    assert job < later_chat


def test_attention_cursor_round_trips_only_version_kind_and_uuid() -> None:
    boundary = Boundary("backtest_job", fake.uuid4(), _moment())

    cursor = encode_attention_cursor(boundary)
    decoded = decode_attention_cursor(cursor)

    assert decoded.source_kind == boundary.source_kind
    assert decoded.source_id == boundary.source_id
    assert not hasattr(decoded, "occurred_at")


@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64",
        "e30",
        "eyJ2IjoyLCJrIjoiY2hhdF90dXJuIiwiaSI6ImJhZCJ9",
    ],
)
def test_attention_cursor_rejects_malformed_shapes(cursor: str) -> None:
    with pytest.raises(CursorShapeError):
        decode_attention_cursor(cursor)
