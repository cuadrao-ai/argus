from __future__ import annotations

import pytest

from argus.domain.business.invoicing.issuance_policy import observed_state


@pytest.mark.parametrize(
    ("state", "ever_unknown", "legal", "expected"),
    [
        ("sending", False, "ACCEPTED", "accepted"),
        ("waiting", False, "ACCEPTED_WITH_OBSERVATIONS", "accepted_conditional"),
        ("waiting", False, "REJECTED", "rejected"),
        ("unknown", True, "REJECTED", "unknown"),
        ("waiting", True, "REJECTED", "unknown"),
        ("unknown", True, "ACCEPTED", "accepted"),
        ("unknown", True, "unreported", "waiting"),
        ("accepted", False, "REJECTED", "accepted"),
        ("rejected", False, "ACCEPTED", "rejected"),
    ],
)
def test_only_confirmed_evidence_can_move_an_unknown_send(
    state, ever_unknown, legal, expected
):
    assert observed_state(state, legal, ever_unknown=ever_unknown) == expected
