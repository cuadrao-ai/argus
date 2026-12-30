"""What each answer does to a sent invoice and to its number."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import get_args

import pytest
from argus.domain.business.invoicing._provider_records import PROCESSING
from argus.domain.business.invoicing.issuance_policy import (
    STAGES,
    Stage,
    failed_state,
    observed_state,
)
from argus.domain.business.invoicing.issue_rows import live


@pytest.mark.parametrize(
    ("state", "ever_unknown", "legal", "processing", "expected"),
    [
        ("sending", False, "ACCEPTED", "REGISTERED", "accepted"),
        (
            "waiting",
            False,
            "ACCEPTED_WITH_OBSERVATIONS",
            "TO_NOTIFY",
            "accepted_conditional",
        ),
        ("waiting", False, "REJECTED", "FINISHED", "rejected"),
        ("unknown", True, "REJECTED", "FINISHED", "unknown"),
        ("waiting", True, "REJECTED", "FINISHED", "unknown"),
        ("unknown", True, "ACCEPTED", "FINISHED", "accepted"),
        ("unknown", True, "unreported", "TO_SEND", "waiting"),
        ("waiting", False, "unreported", "FAILED", "unknown"),
        ("accepted", False, "REJECTED", "FINISHED", "accepted"),
        ("rejected", False, "ACCEPTED", "FINISHED", "rejected"),
        ("not_sent", False, "ACCEPTED", "FINISHED", "not_sent"),
    ],
)
def test_only_confirmed_evidence_can_move_an_unknown_send(
    state, ever_unknown, legal, processing, expected
):
    assert observed_state(state, legal, processing, ever_unknown=ever_unknown) == expected


@pytest.mark.parametrize("processing", sorted({*PROCESSING, "unreported"} - {"FINISHED"}))
@pytest.mark.parametrize(
    ("state", "ever_unknown"), [("sending", False), ("waiting", False), ("unknown", True)]
)
def test_a_rejection_waits_until_the_service_has_finished(
    state, ever_unknown, processing
):
    """The service can send the same document again, and it can still be accepted."""
    open_rejection = observed_state(
        state, "REJECTED", processing, ever_unknown=ever_unknown
    )
    assert open_rejection == "waiting"
    accepted = observed_state(
        open_rejection, "ACCEPTED", "FINISHED", ever_unknown=ever_unknown
    )
    assert accepted == "accepted"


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


def test_an_invoice_can_be_edited_in_the_stages_where_the_app_lets_a_person_edit():
    """The server refuses an edit while a send can count. The app reads the stage,
    and runs the same table."""

    edit = json.loads(
        files("cuadrao_shared").joinpath("invoice_edit_cases.json").read_text("utf-8")
    )
    assert set(edit) == set(get_args(Stage))
    assert edit["draft"] and not live(None)
    for state, stage in STAGES.items():
        assert live({"state": state}) is not edit[stage], state
