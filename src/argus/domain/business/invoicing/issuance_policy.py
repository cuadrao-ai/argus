"""The legal disposition is owned by a correlated provider observation."""

from typing import Literal

SendState = Literal[
    "sending", "waiting", "unknown", "accepted", "accepted_conditional", "rejected"
]
ACCEPTED = frozenset({"accepted", "accepted_conditional"})
TERMINAL = ACCEPTED | {"rejected"}


def observed_state(current: SendState, legal: str, *, ever_unknown: bool) -> SendState:
    if current in TERMINAL:
        return current
    if legal == "ACCEPTED":
        return "accepted"
    if legal == "ACCEPTED_WITH_OBSERVATIONS":
        return "accepted_conditional"
    if legal == "REJECTED":
        return "unknown" if ever_unknown else "rejected"
    return "waiting" if legal == "unreported" else "unknown"
