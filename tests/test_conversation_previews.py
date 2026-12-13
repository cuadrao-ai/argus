
import pytest
from argus.domain.conversation_previews import project_conversation_preview


@pytest.mark.parametrize(
    "marker,kind",
    [
        ("result_card", "result"),
        ("confirmation_card", "confirmation"),
        ("result_fact_bank", "result"),
    ],
)
def test_old_artifact_prose_never_enters_preview(marker, kind):
    projected = project_conversation_preview(
        {
            "role": "assistant",
            "content": "Saved English prose",
            "metadata": {marker: {"symbols": ["NVDA"]}},
        }
    )
    assert projected.kind == kind
    assert projected.text is None
    assert "Saved English" not in projected.model_dump_json()


def test_user_text_remains_verbatim_even_with_artifact_metadata():
    projected = project_conversation_preview(
        {"role": "user", "content": "My English idea", "metadata": {"result_card": {}}}
    )
    assert projected.kind == "text"
    assert projected.text == "My English idea"


def test_confirmation_preview_symbols_come_from_canonical_payload():
    symbols = ["AAPL", "MSFT"]
    projected = project_conversation_preview(
        {
            "role": "assistant",
            "content": "PRIVATE CONFIRMATION PROSE",
            "metadata": {
                "confirmation_card": {
                    "title": "Wrong rendered asset label",
                    "symbols": ["STALE"],
                    "strategy_type": "dca_accumulation",
                },
                "confirmation_payload": {"strategy": {"asset_universe": symbols}},
            },
        }
    )
    assert projected.kind == "confirmation"
    assert projected.symbols == symbols
    assert projected.template == "dca_accumulation"
    assert projected.text is None
    assert "Wrong rendered asset label" not in projected.model_dump_json()


@pytest.mark.parametrize("role", ["system", "tool"])
def test_internal_message_content_is_never_a_public_preview(role):
    projected = project_conversation_preview(
        {"role": role, "content": "INTERNAL PROVIDER DETAILS", "metadata": {}}
    )
    assert projected.kind == "unavailable"
    assert projected.text is None
    assert "INTERNAL PROVIDER DETAILS" not in projected.model_dump_json()
