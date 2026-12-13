"""The transcript read derives an answer's decision from the rows that own it.

A stored stamp on a message is a transport copy. The read must show the
current decision_notes row for a result card and for a computed answer, drop a
stamp the owner no longer backs, and keep the copy only when the owner cannot
be read at all.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from argus.api.decision_contract import DecisionComputation, DecisionNote
from argus.api.decision_message_reads import repair_message_decisions
from argus.api.schemas import Message
from faker import Faker

fake = Faker()
NOW = datetime(2026, 9, 8, 12, tzinfo=timezone.utc)


def _artifact_decision(
    artifact_id: str, state: str, *, at: datetime = NOW
) -> DecisionNote:
    return DecisionNote(
        id=fake.uuid4(),
        idea_id=fake.uuid4(),
        idea_version_id=fake.uuid4(),
        evidence_artifact_id=artifact_id,
        decision_state=state,  # type: ignore[arg-type]
        created_at=at,
        updated_at=at,
    )


def _answer_decision(message_id: str, state: str, *, at: datetime = NOW) -> DecisionNote:
    return DecisionNote(
        id=fake.uuid4(),
        source_message_id=message_id,
        computation=DecisionComputation(kind="savings_projection", inputs={"months": 9}),
        decision_state=state,  # type: ignore[arg-type]
        created_at=at,
        updated_at=at,
    )


def _message(
    message_id: str, metadata: dict[str, Any], *, role: str = "assistant"
) -> Message:
    return Message(
        id=message_id,
        conversation_id="conversation-1",
        role=role,  # type: ignore[arg-type]
        content=fake.sentence(),
        created_at=NOW,
        metadata=metadata,
    )


def test_result_card_and_computed_answer_take_their_decision_from_the_owner() -> None:
    artifact_id = fake.uuid4()
    card_message = _message(
        "card-1",
        {
            "result_card": {"title": "AAPL", "evidence_artifact_id": artifact_id},
            "result_run_id": fake.uuid4(),
        },
    )
    answer_message = _message(
        "answer-1",
        {"computation": {"kind": "savings_projection", "inputs": {"months": 9}}},
    )
    plain = _message("plain-1", {})
    user_turn = _message(
        "user-1", {"computation": {"kind": "x", "inputs": {}}}, role="user"
    )
    card_decision = _artifact_decision(artifact_id, "promising")
    answer_decision = _answer_decision("answer-1", "watching")
    requested: list[tuple[list[str], list[str]]] = []

    def load(artifact_ids: list[str], message_ids: list[str]) -> dict[str, DecisionNote]:
        requested.append((artifact_ids, message_ids))
        return {artifact_id: card_decision, "answer-1": answer_decision}

    repaired = repair_message_decisions(
        [card_message, answer_message, plain, user_turn], load_decisions=load
    )

    assert requested == [([artifact_id], ["answer-1"])]
    card = repaired[0].metadata
    assert card["decision_note_id"] == card_decision.id
    assert card["decision_state"] == "promising"
    assert card["result_card"]["decision_note_id"] == card_decision.id
    assert card["result_card"]["decision_state"] == "promising"
    assert card["result_card"]["evidence_lifecycle"] == "decided"
    answer = repaired[1].metadata
    assert answer["decision_note_id"] == answer_decision.id
    assert answer["decision_state"] == "watching"
    assert answer["computation"] == answer_message.metadata["computation"]
    assert repaired[2] is plain
    assert repaired[3] is user_turn


def test_a_stamp_the_owner_no_longer_backs_is_dropped_and_a_newer_row_wins() -> None:
    artifact_id = fake.uuid4()
    stale_card = _message(
        "card-1",
        {
            "decision_note_id": "gone",
            "decision_state": "rejected",
            "result_card": {
                "evidence_artifact_id": artifact_id,
                "decision_note_id": "gone",
                "decision_state": "rejected",
                "evidence_lifecycle": "decided",
            },
        },
    )
    stale_answer = _message(
        "answer-1",
        {
            "computation": {"kind": "savings_projection", "inputs": {}},
            "decision_note_id": "older",
            "decision_state": "rejected",
        },
    )
    newer = _answer_decision("answer-1", "promising", at=NOW + timedelta(minutes=1))

    repaired = repair_message_decisions(
        [stale_card, stale_answer],
        load_decisions=lambda _artifacts, _messages: {"answer-1": newer},
    )

    card = repaired[0].metadata
    assert "decision_note_id" not in card and "decision_state" not in card
    assert "decision_note_id" not in card["result_card"]
    assert "decision_state" not in card["result_card"]
    answer = repaired[1].metadata
    assert answer["decision_note_id"] == newer.id
    assert answer["decision_state"] == "promising"


def test_an_unreadable_owner_keeps_the_copy_and_untouched_pages_load_nothing() -> None:
    stamped = _message(
        "answer-1",
        {
            "computation": {"kind": "savings_projection", "inputs": {}},
            "decision_note_id": "kept",
            "decision_state": "watching",
        },
    )
    calls: list[int] = []

    unchanged = repair_message_decisions(
        [stamped], load_decisions=lambda _a, _m: calls.append(1) or None
    )
    untouched = repair_message_decisions(
        [_message("plain-1", {})], load_decisions=lambda _a, _m: calls.append(2) or {}
    )

    assert unchanged == [stamped]
    assert untouched[0].metadata == {}
    assert calls == [1]
