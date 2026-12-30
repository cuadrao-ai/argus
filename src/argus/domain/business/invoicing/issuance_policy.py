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
#: The kinds whose number has a last day. The request states it, and so does
#: the invoice once it is accepted.
NUMBER_EXPIRES = frozenset({"E31"})

Stage = Literal["draft", "issued", "processing", "rejected", "uncertain"]
#: The one tab and badge of an invoice, from its last send.
STAGES: dict[SendState, Stage] = {
    "sending": "processing",
    "waiting": "processing",
    "unknown": "uncertain",
    "accepted": "issued",
    "accepted_conditional": "issued",
    "rejected": "rejected",
    "not_sent": "draft",
}
#: The stages that wait for a person, and that the list also shows as one.
TO_RESOLVE: frozenset[Stage] = frozenset({"rejected", "uncertain"})

#: The one refusal that is worth sending the same bytes again at once.
TEMPORARY_REFUSAL = "temporary_authority_error"
_NUMBER_TAKEN = frozenset({"number_already_used", "number_in_progress"})
_DECISIONS: dict[str, SendState] = {
    "ACCEPTED": "accepted",
    "ACCEPTED_WITH_OBSERVATIONS": "accepted_conditional",
    "REJECTED": "rejected",
}


def decision(legal: str, processing: str) -> SendState | None:
    """What the authority decided for good, or None. Until the service has finished,
    it can send a rejected document again, and that one can still be accepted."""

    if legal == "REJECTED" and processing != "FINISHED":
        return None
    return _DECISIONS.get(legal)


def observed_state(
    current: SendState, legal: str, processing: str, *, ever_unknown: bool
) -> SendState:
    if current in TERMINAL:
        return current
    decided = decision(legal, processing)
    if decided == "rejected" and ever_unknown:
        return "unknown"
    if decided is not None:
        return decided
    failed = legal == "unreported" and processing == "FAILED"
    return "unknown" if failed else "waiting"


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
