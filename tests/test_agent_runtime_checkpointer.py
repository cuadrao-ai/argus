from __future__ import annotations

from argus.agent_runtime.state.models import ConfirmationPayload, StrategySummary
from argus.api import state as api_state


def test_checkpoint_serializer_round_trips_plain_values() -> None:
    serde = api_state.build_agent_runtime_checkpoint_serde()
    payload = {"status": "ready", "count": 0, "note": None}

    serialized = serde.dumps_typed(payload)
    restored = serde.loads_typed(serialized)

    assert serialized[0] == "msgpack"
    assert restored == payload


def test_confirmation_payload_preserves_validated_launch_payload() -> None:
    payload = ConfirmationPayload(
        strategy=StrategySummary(
            strategy_type="buy_and_hold",
            asset_universe=["AAPL"],
            date_range="past year",
        ),
        optional_parameters={},
        launch_payload={
            "strategy_type": "buy_and_hold",
            "symbol": "AAPL",
            "symbols": ["AAPL"],
            "timeframe": "1D",
            "date_range": {"start": "2025-05-13", "end": "2026-05-13"},
            "sizing_mode": "capital_amount",
            "capital_amount": 1000,
            "benchmark_symbol": "SPY",
        },
        validation={"status": "ready_to_run", "executable": True},
    )

    restored = ConfirmationPayload.model_validate(payload.model_dump(mode="python"))

    assert restored.launch_payload is not None
    assert restored.launch_payload["symbol"] == "AAPL"
    assert restored.validation["executable"] is True
