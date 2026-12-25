"""What each answer does to a sent invoice and to its number."""

from __future__ import annotations

import pytest
from argus.domain.business.invoicing.issuance_policy import failed_state, observed_state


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
        ("not_sent", False, "ACCEPTED", "not_sent"),
    ],
)
def test_only_confirmed_evidence_can_move_an_unknown_send(
    state, ever_unknown, legal, expected
):
    assert observed_state(state, legal, ever_unknown=ever_unknown) == expected


@pytest.mark.parametrize(
    ("code", "no_document", "first_contact", "expected"),
    [
        ("transport_uncertain", False, True, ("unknown", None)),
        ("identity_mismatch", False, True, ("unknown", None)),
        ("service_unreachable", True, True, ("not_sent", False)),
        ("provider_refused", True, False, ("not_sent", False)),
        ("temporary_authority_error", True, False, ("not_sent", False)),
        ("number_already_used", True, True, ("not_sent", True)),
        ("number_in_progress", True, True, ("not_sent", True)),
        ("number_already_used", True, False, ("unknown", None)),
        ("number_in_progress", True, False, ("unknown", None)),
    ],
)
def test_only_a_sure_refusal_frees_a_number(code, no_document, first_contact, expected):
    assert (
        failed_state(code, no_document=no_document, first_contact=first_contact)
        == expected
    )
