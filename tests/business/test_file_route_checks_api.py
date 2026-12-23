"""A file route answers every check it already had before a person waits for, or
takes, a turn, and the turn is the signed-in person's."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.api import documents, profile_images
from argus.api.business import (
    BusinessContext,
    require_business,
    require_ingestion_context,
)
from argus.api.documents import documents_service
from argus.api.ingestion import ingestion_hub
from argus.domain.business.service import BusinessService

from tests.business import test_business_api as business
from tests.business import test_membership_api as memberships
from tests.business.test_business_api import BASE, Owner

alice = memberships.alice
bob = business.bob
invitations_configured = memberships.invitations_configured
OPENINGS = ("/receipts/{receipt}/source", "/receipts/{receipt}/preview")
PICTURE = "/spaces/{space}/appearance/assets"


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Whose turns were taken, in order."""

    taken: list[str] = []

    class Openings(dict):
        def setdefault(self, person, turn):
            taken.append(person)
            return super().setdefault(person, turn)

    take = profile_images._picture_uploads.take

    def picture(person, *, limit):
        taken.append(person)
        return take(person, limit=limit)

    monkeypatch.setattr(documents, "_openings", Openings(), raising=False)
    monkeypatch.setattr(profile_images._picture_uploads, "take", picture)
    return taken


NO_DOCUMENTS = "argus.api.documents.documents_service"
NO_INGESTION = "argus.api.ingestion.ingestion_enabled"


@pytest.mark.parametrize(
    ("off", "caller", "status"),
    [
        (None, "nobody", 401),
        (NO_DOCUMENTS, "nobody", 404),
        (NO_DOCUMENTS, "alice", 404),
        (NO_INGESTION, "nobody", 404),
        (NO_INGESTION, "alice", 404),
    ],
    ids=[
        "signed-out",
        "no-documents-signed-out",
        "no-documents",
        "no-ingestion-signed-out",
        "no-ingestion",
    ],
)
@pytest.mark.parametrize("path", [*OPENINGS, PICTURE], ids=["source", "preview", "picture"])
def test_a_refused_request_never_takes_a_turn(
    alice: Owner, monkeypatch, turns, path, off, caller, status
) -> None:
    receipt = alice.upload(consent=False).json()["id"]
    path = BASE + path.format(receipt=receipt, space=alice.scope().owner.space_id)
    if off:
        monkeypatch.setattr(off, lambda: None)
    answer = alice.client.request(
        "POST" if "/spaces/" in path else "GET",
        path,
        headers=alice.auth if caller == "alice" else {},
    )
    assert answer.status_code == status, answer.text
    assert turns == []


@pytest.mark.parametrize("path", OPENINGS, ids=["source", "preview"])
def test_a_grant_that_is_not_live_never_takes_a_turn(alice: Owner, turns, path) -> None:
    receipt = alice.upload(consent=False).json()["id"]
    answer = alice.client.get(
        BASE + path.format(receipt=receipt),
        headers={**alice.auth, "X-Business-Grant": str(uuid4())},
    )
    assert answer.status_code == 403, answer.text
    assert turns == []


@pytest.mark.parametrize("path", OPENINGS, ids=["source", "preview"])
def test_a_turn_is_the_signed_in_persons_in_any_business(
    alice: Owner, bob: Owner, turns, path
) -> None:
    receipt = alice.upload(consent=False).json()["id"]
    grant = memberships.join(alice, bob, "admin")
    path = BASE + path.format(receipt=receipt)
    for headers in (alice.auth, {**bob.auth, "X-Business-Grant": grant}):
        assert alice.client.get(path, headers=headers).status_code == 200
    assert turns == [alice.person, bob.person]


@pytest.mark.parametrize("path", OPENINGS, ids=["source", "preview"])
def test_the_person_comes_from_the_business_check_and_nowhere_else(
    alice: Owner, monkeypatch, path
) -> None:
    receipt = alice.upload(consent=False).json()["id"]
    context = BusinessContext(
        alice.scope(), BusinessService(documents_service(), ingestion_hub().sink)
    )
    overrides = alice.client.app.dependency_overrides
    monkeypatch.setitem(overrides, require_business, lambda: context)
    monkeypatch.setitem(overrides, require_ingestion_context, lambda: None)
    monkeypatch.setattr(
        "argus.api.routers.business_receipt_preview.require_business", lambda *_: context
    )
    answer = alice.client.get(BASE + path.format(receipt=receipt), headers=alice.auth)
    assert answer.status_code == 200, answer.text
