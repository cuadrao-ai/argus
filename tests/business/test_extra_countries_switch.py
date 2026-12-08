"""A Business is in the Dominican Republic only, other countries behind one
server switch that is off by default.

Off, the server offers DO alone and both creation routes refuse US and CA. A
Business that already has another country saved keeps it and keeps saving. On,
the server offers every country in the registry."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.domain.business.country import COUNTRIES
from fastapi.testclient import TestClient

from tests.business.test_business_api import ALICE, Owner

SWITCH = "CUADRAO_BUSINESS_EXTRA_COUNTRIES_ENABLED"
EXTRA = sorted(set(COUNTRIES) - {"DO"})


@pytest.fixture
def extra_countries_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # Set, not deleted: an absent name would be refilled from a worktree .env.
    monkeypatch.setenv(SWITCH, "false")


@pytest.fixture
def alice(biz: TestClient, identities) -> Owner:  # noqa: ANN001
    return Owner(biz, ALICE, identities[ALICE]["id"])


def _offered(owner: Owner) -> list[str]:
    listed = owner.get("/spaces")
    assert listed.status_code == 200, listed.text
    return listed.json()["countries"]


def test_off_the_server_offers_the_dominican_republic_only(
    alice: Owner, extra_countries_off: None
) -> None:
    assert _offered(alice) == ["DO"]


def test_on_the_server_offers_every_country(
    alice: Owner, extra_countries_on: None
) -> None:
    assert _offered(alice) == list(COUNTRIES)


@pytest.mark.parametrize("country", EXTRA)
def test_off_the_first_business_refuses_another_country(
    alice: Owner, extra_countries_off: None, country: str
) -> None:
    unknown = alice.start({"country": "XX"})
    refused = alice.start({"country": country})
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == unknown.json()["code"] == "validation_error"
    assert sorted(refused.json()) == sorted(unknown.json())
    assert alice.get("/space").status_code == 404


@pytest.mark.parametrize("country", EXTRA)
def test_off_an_added_business_refuses_another_country(
    alice: Owner, extra_countries_off: None, country: str
) -> None:
    first = alice.start({}).json()
    unknown = alice.post("/spaces", {"name": "Otro", "country": "XX"}, key=str(uuid4()))
    refused = alice.post(
        "/spaces", {"name": "Otro", "country": country}, key=str(uuid4())
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == unknown.json()["code"] == "validation_error"
    assert sorted(refused.json()) == sorted(unknown.json())
    listed = alice.get("/spaces").json()["spaces"]
    assert [space["space_id"] for space in listed] == [first["id"]]


def test_off_the_dominican_republic_is_still_accepted(
    alice: Owner, extra_countries_off: None
) -> None:
    assert alice.start({"country": "DO"}).status_code == 201
    added = alice.post("/spaces", {"name": "Otro", "country": "DO"}, key=str(uuid4()))
    assert added.status_code == 201, added.text


def test_off_a_business_saved_in_another_country_still_reads_and_saves(
    alice: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SWITCH, "true")
    started = alice.start({"name": "Taller", "country": "US"})
    assert started.status_code == 201, started.text
    monkeypatch.setenv(SWITCH, "false")

    path = f"/api/v1/business/spaces/{started.json()['id']}/profile"
    before = alice.client.get(path, headers=alice.auth)
    assert before.status_code == 200, before.text
    assert (before.json()["country"], before.json()["currency"]) == ("US", "USD")
    saved = alice.client.patch(
        path,
        headers={**alice.auth, "Idempotency-Key": str(uuid4())},
        json={
            "expected_revision": before.json()["revision"],
            "details": {"address": "Calle Sol 10"},
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["details"]["address"] == "Calle Sol 10"
    assert (saved.json()["country"], saved.json()["currency"]) == ("US", "USD")
    for read in ("/space", "/workspace"):
        body = alice.get(read).json()
        assert (body["country"], body["currency"]) == ("US", "USD")
    # The first-Business call is the web's "make sure it exists": it answers
    # the saved Business whatever the switch says.
    again = alice.start({})
    assert again.status_code == 200, again.text
    assert again.json()["country"] == "US"
