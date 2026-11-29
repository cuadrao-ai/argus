from typing import get_args

import pytest
from argus.agent_runtime.state.models import (
    AmbiguousField,
    ArtifactActionRecoveryFacts,
    ConversationMessage,
    ExtractedFieldValue,
    ResolutionProvenance,
    RunState,
    SimplificationOption,
    StructuredActionContext,
    TaskSnapshot,
    ThreadState,
    UnsupportedConstraint,
    normalize_resolution_provenance_items,
)
from pydantic import ValidationError


@pytest.mark.parametrize(
    "intent", get_args(get_args(RunState.model_fields["intent"].annotation)[0])
)
def test_checkpoint_preserves_the_existing_interpreter_intent(intent: str) -> None:
    state = RunState(current_user_message="", intent=intent)
    restored = RunState.model_validate_json(state.model_dump_json())
    snapshot = TaskSnapshot(latest_task_type=restored.intent)

    assert restored.intent == intent
    assert (
        TaskSnapshot.model_validate_json(snapshot.model_dump_json()).latest_task_type
        == intent
    )


def test_resolution_provenance_normalizer_skips_invalid_legacy_items() -> None:
    normalized = normalize_resolution_provenance_items(
        [
            {
                "field": "asset_universe",
                "raw_text": "AAPL",
                "source": "user_mention",
                "candidate_kind": "asset",
                "canonical_symbol": "AAPL",
            },
            {
                "field": "asset_universe",
                "raw_text": "legacy asset",
                "source": "legacy_regex_router",
                "candidate_kind": "asset",
            },
            "not-a-provenance-dict",
        ]
    )

    assert normalized == [
        ResolutionProvenance(
            field="asset_universe",
            raw_text="AAPL",
            source="user_mention",
            candidate_kind="asset",
            canonical_symbol="AAPL",
        )
    ]


def test_artifact_action_recovery_facts_reject_unknown_status() -> None:
    with pytest.raises(ValidationError):
        ArtifactActionRecoveryFacts(
            action_type="retry_failed_action",
            status="retry_this_somehow",
        )


def test_structured_retry_action_exposes_canonical_failed_action_id() -> None:
    action = StructuredActionContext(
        type="retry_failed_action",
        payload={"failed_action_id": " failed-1 "},
    )

    assert action.failed_action_artifact_id == "failed-1"


def test_structured_action_does_not_infer_failed_action_id_for_other_actions() -> None:
    action = StructuredActionContext(
        type="run_backtest",
        payload={"failed_action_id": "failed-1"},
    )

    assert action.failed_action_artifact_id is None


def test_run_state_starts_fresh_but_thread_state_keeps_history() -> None:
    thread = ThreadState(
        thread_id="thread-1",
        message_history=[ConversationMessage(role="user", content="backtest Apple")],
        thread_metadata={"latest_task_type": "backtest_execution"},
        latest_task_snapshot=TaskSnapshot(latest_task_type="backtest_execution"),
        artifact_references=[],
    )

    state = RunState.new(
        current_user_message="now try Tesla",
        recent_thread_history=thread.message_history,
    )

    assert state.current_user_message == "now try Tesla"
    assert state.recent_thread_history == thread.message_history
    assert state.recent_thread_history is not thread.message_history
    assert state.recent_thread_history[0] is not thread.message_history[0]
    assert state.recent_thread_history[0].role == "user"
    assert state.tool_call_records == []
    assert state.confirmation_payload is None

    state.recent_thread_history[0].content = "backtest Tesla"
    state.recent_thread_history.append(
        ConversationMessage(role="assistant", content="Tesla draft prepared.")
    )

    assert len(state.recent_thread_history) == 2
    assert thread.message_history == [
        ConversationMessage(role="user", content="backtest Apple")
    ]


def test_extraction_models_capture_resolution_states() -> None:
    extracted = ExtractedFieldValue(
        raw_value="sell when RSI > 70",
        normalized_value="exit when RSI rises above 70",
        status="resolved",
    )
    ambiguous = AmbiguousField(
        field_name="exit_logic",
        raw_value="sell if RSI is not above 70",
        candidate_normalized_value="exit when RSI rises above 70",
        reason_code="negation_or_conditional_reversal",
    )
    unsupported = UnsupportedConstraint(
        category="unsupported_time_granularity",
        raw_value="sell at market open",
        explanation="Market-open execution timing is not supported in this runtime slice.",
        simplification_options=[
            SimplificationOption(
                label="Retry with daily bars",
                replacement_values={"timeframe": "1D"},
            ),
        ],
    )

    assert extracted.status == "resolved"
    assert extracted.normalized_value == "exit when RSI rises above 70"
    assert ambiguous.reason_code == "negation_or_conditional_reversal"
    assert unsupported.simplification_options[0].label == "Retry with daily bars"
    assert unsupported.simplification_options[0].replacement_values == {"timeframe": "1D"}


def test_simplification_option_serializes_nested_frozen_payloads() -> None:
    unsupported = UnsupportedConstraint(
        category="indicator",
        raw_value="ATR 14",
        explanation="ATR is not executable as a rule yet.",
        simplification_options=[
            SimplificationOption(
                label="Use moving-average crossover",
                replacement_values={
                    "strategy_type": "signal_strategy",
                    "entry_rule": {
                        "type": "moving_average_crossover",
                        "fast_indicator": "sma",
                        "fast_period": 50,
                    },
                },
            )
        ],
    )

    dumped = unsupported.model_dump(mode="python")

    assert dumped["simplification_options"][0]["replacement_values"] == {
        "strategy_type": "signal_strategy",
        "entry_rule": {
            "type": "moving_average_crossover",
            "fast_indicator": "sma",
            "fast_period": 50,
        },
    }
