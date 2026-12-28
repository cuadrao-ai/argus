"""The server saves and reads only the wordings the Business consent screen has had."""

from __future__ import annotations

import pytest

from tests.business.test_business_api import Owner, alice  # noqa: F401

OLDER = "75cfe4cb3fa507c5"
CURRENT = "40fb5f76ad5c59a1"


@pytest.mark.parametrize("version", [OLDER, CURRENT])
def test_an_acceptance_of_any_past_wording_is_saved_and_read(
    alice: Owner,  # noqa: F811
    version: str,
) -> None:
    unread = alice.get("/consent", version=version)
    assert (unread.status_code, unread.json()["accepted_at"]) == (200, None)
    saved = alice.post("/consent", {"version": version})
    assert saved.status_code == 200, saved.text
    assert saved.json()["accepted_at"]
    assert alice.get("/consent", version=version).json() == saved.json()


@pytest.mark.parametrize("version", ["0123456789abcdef", f"{CURRENT[:-1]}2"])
def test_a_wording_the_screen_never_had_is_refused_like_a_badly_formed_one(
    alice: Owner,  # noqa: F811
    version: str,
) -> None:
    def refusals(sent: str) -> list[tuple[int, str, str]]:
        answers = (
            alice.get("/consent", version=sent),
            alice.post("/consent", {"version": sent}),
        )
        return [
            (answer.status_code, answer.json().get("code"), answer.json().get("detail"))
            for answer in answers
        ]

    assert refusals(version) == refusals("v1")
    assert [status for status, _, _ in refusals(version)] == [422, 422]
