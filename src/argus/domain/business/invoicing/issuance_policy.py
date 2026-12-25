"""What an answer, or no answer, does to a sent invoice and to its number."""

from typing import Literal

SendState = Literal[
    "sending",
    "waiting",
    "unknown",
    "accepted",
    "accepted_conditional",
    "rejected",
    "not_sent",
]
ACCEPTED = frozenset({"accepted", "accepted_conditional"})
#: The attempt is over and there is no invoice. The person may send again.
CLOSED = frozenset({"rejected", "not_sent"})
TERMINAL = ACCEPTED | CLOSED

#: The one refusal that is worth sending the same bytes again at once.
TEMPORARY_REFUSAL = "temporary_authority_error"
_NUMBER_TAKEN = frozenset({"number_already_used", "number_in_progress"})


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


def failed_state(
    code: str, *, no_document: bool, first_contact: bool
) -> tuple[SendState, bool | None]:
    """The state after a send that returned no document, and whether its number
    is used. A taken number was used by another tool on the first contact. On
    any later one it can be our own earlier send, so the result is unknown."""

    if not no_document:
        return "unknown", None
    if code in _NUMBER_TAKEN:
        return ("not_sent", True) if first_contact else ("unknown", None)
    return "not_sent", False
