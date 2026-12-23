"""Hermetic transport contract behind the existing Business surface gate."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.business import require_business_person, require_business_surface
from argus.api.routers import business_lifecycle as transport
from argus.domain.business.lifecycle import BusinessLifecycleError, LifecycleResult
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_business_lifecycle_postgres import shared, users, world  # noqa: F401

SPACE = str(uuid4())
ACTOR = str(uuid4())
CLOSED = datetime(2026, 10, 18, tzinfo=timezone.utc)


class Service:
    def __init__(self):
        self.calls = []
        self.error = None

    def close(self, **command):
        return self.command("close", command)

    def reopen(self, **command):
        return self.command("reopen", command)

    def command(self, action, command):
        self.calls.append((action, command))
        if self.error:
            raise BusinessLifecycleError(self.error)
        return LifecycleResult(
            SPACE, "Taller Luna", CLOSED if action == "close" else None
        )

    def owned_spaces(self, owner_id):
        self.calls.append(("owned", owner_id))
        return (
            {
                "space_id": SPACE,
                "name": "Taller Luna",
                "grant_id": str(uuid4()),
                "member_count": 1,
                "has_other_owner": True,
                "reopen_until": CLOSED,
                "export_windows": [
                    {
                        "start": "2025-01-01",
                        "end": "2025-12-31",
                        "record_count": 12,
                    }
                ],
                "members": [
                    {
                        "grant_id": str(uuid4()),
                        "name": "Rosa",
                        "shown_as": "name",
                        "eligible": False,
                        "reason": "not_admin",
                    }
                ],
            },
        )


@pytest.fixture
def client():
    app = FastAPI()

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "lifecycle-test"
        return await call_next(request)

    service = Service()
    app.include_router(transport.router, prefix="/api/v1")
    app.dependency_overrides[require_business_surface] = lambda: None
    app.dependency_overrides[require_business_person] = lambda: SimpleNamespace(
        person_id=ACTOR
    )
    app.dependency_overrides[transport.require_lifecycle] = lambda: service
    with TestClient(app) as browser:
        yield browser, service, app


@pytest.mark.parametrize("action", ["close", "reopen"])
def test_command_uses_authenticated_actor_and_preserves_key(client, action):
    browser, service, _ = client
    body = {"confirmation": "Taller Luna"} if action == "close" else None
    response = browser.post(
        f"/api/v1/business/spaces/{SPACE}/{action}",
        json=body,
        headers={"Idempotency-Key": "command-1"},
    )
    assert response.status_code == 200, response.text
    command = {"owner_id": ACTOR, "space_id": SPACE, "idempotency_key": "command-1"}
    if action == "close":
        command["confirmation"] = "Taller Luna"
    assert service.calls == [(action, command)]
    assert response.json()["space_id"] == SPACE
    assert (response.json()["reopen_until"] is not None) == (action == "close")
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "code,status",
    [
        ("business_name_mismatch", 422),
        ("invalid_idempotency_key", 422),
        ("business_record_not_found", 404),
        ("business_reopen_expired", 409),
        ("idempotency_conflict", 409),
    ],
)
def test_domain_refusals_are_private_typed_problems(client, code, status):
    browser, service, _ = client
    service.error = code
    response = browser.post(
        f"/api/v1/business/spaces/{SPACE}/close",
        json={"confirmation": "Taller Luna"},
        headers={"Idempotency-Key": "close-1"},
    )
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "body,key",
    [
        ({}, "key"),
        ({"confirmation": 4}, "key"),
        ({"confirmation": "Luna", "owner_id": ACTOR}, "key"),
        ({"confirmation": "Luna"}, None),
    ],
)
def test_invalid_commands_never_reach_the_service(client, body, key):
    browser, service, _ = client
    headers = {"Idempotency-Key": key} if key else {}
    response = browser.post(
        f"/api/v1/business/spaces/{SPACE}/close", json=body, headers=headers
    )
    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.skipif(not shared.DSN, reason="Disposable database required")
@pytest.mark.parametrize("actor", ["owner", "other", "guest", "missing"])
def test_real_database_route_enforces_owner_and_closed_member_access(
    client,
    world,  # noqa: F811
    actor,
):
    from argus.domain.business.lifecycle import PostgresBusinessLifecycle

    browser, _, app = client
    pool, space, identities, access, _ = world
    actor_id = identities.get(actor, str(uuid4()))
    app.dependency_overrides[require_business_person] = lambda: SimpleNamespace(
        person_id=actor_id
    )
    app.dependency_overrides[transport.require_lifecycle] = (
        lambda: PostgresBusinessLifecycle(pool)
    )
    result = browser.post(
        f"/api/v1/business/spaces/{space.id}/close",
        json={"confirmation": space.name},
        headers={"Idempotency-Key": "route-close"},
    )
    if actor == "owner":
        assert result.status_code == 200, result.text
        assert access.spaces_for(identities["other"]) == ()
        listed = access.closed_spaces_for(identities["owner"])
        assert [item.space_id for item in listed] == [space.id]
        reopened = browser.post(
            f"/api/v1/business/spaces/{space.id}/reopen",
            headers={"Idempotency-Key": "route-reopen"},
        )
        assert reopened.status_code == 200, reopened.text
        assert access.spaces_for(identities["other"])
    else:
        assert result.status_code == 404
        assert result.json()["detail"]["code"] == "business_record_not_found"
        assert access.closed_spaces_for(identities["owner"]) == ()


def test_discovery_uses_authenticated_owner_without_a_pilot_gate(client):
    browser, service, app = client
    answer = browser.get("/api/v1/business/owned-spaces?owner_id=someone-else")
    assert answer.status_code == 200
    assert service.calls[0][1] == ACTOR
    service.calls.clear()
    del app.dependency_overrides[require_business_surface]
    answer = browser.get("/api/v1/business/owned-spaces?owner_id=someone-else")
    assert answer.status_code == 200
    assert service.calls[0][1] == ACTOR


def test_preview_carries_member_count_reopen_deadline_and_eligibility(client):
    browser, _, _ = client
    [owned] = browser.get("/api/v1/business/owned-spaces").json()["spaces"]
    assert owned["member_count"] == 1
    assert owned["has_other_owner"] is True
    assert owned["reopen_until"] == "2026-10-18T00:00:00Z"
    assert owned["export_windows"] == [
        {
            "start": "2025-01-01",
            "end": "2025-12-31",
            "record_count": 12,
        }
    ]
    assert owned["members"][0]["eligible"] is False
    assert owned["members"][0]["reason"] == "not_admin"


def test_actual_application_mounts_lifecycle_and_transfer_behind_the_surface_gate():
    from argus.api.main import app

    paths = {route.path for route in app.routes}
    assert "/api/v1/business/owned-spaces" in paths
    assert "/api/v1/business/ownership-transfers" in paths
    assert "/api/v1/business/spaces/{space_id}/close" in paths


@pytest.mark.skipif(not shared.DSN, reason="Disposable database required")
def test_a_grant_header_on_a_closed_business_reads_closed_not_removed(
    world,  # noqa: F811
    monkeypatch,
):
    import psycopg
    from argus.api import business as business_api
    from argus.domain.business.lifecycle import PostgresBusinessLifecycle
    from fastapi import HTTPException

    pool, space, identities, access, member = world
    monkeypatch.setattr(business_api, "business_access", lambda: access)
    request = SimpleNamespace(
        headers={business_api.GRANT_HEADER: member.id},
        state=SimpleNamespace(request_id="closed-grant"),
    )

    def refusal() -> tuple[int, str]:
        with pytest.raises(HTTPException) as refused:
            business_api.chosen_scope(request, identities["other"])
        return refused.value.status_code, refused.value.detail["code"]

    PostgresBusinessLifecycle(pool).close(
        owner_id=identities["owner"],
        space_id=space.id,
        confirmation=space.name,
        idempotency_key="closed-grant",
    )
    assert refusal() == (403, "business_closed")
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set revoked_at=now() where id=%s",
            (member.id,),
        )
    assert refusal() == (403, "business_grant_not_live")


def test_export_window_counts_follow_the_exports_own_selection():
    from argus.domain.business.lifecycle import export_windows

    activity, recorded, undated = uuid4(), uuid4(), uuid4()
    activities = [
        {
            "activity_id": str(activity),
            "occurred_at": "2020-03-05T12:00:00+00:00",
            "time_zone": "America/Santo_Domingo",
        }
    ]
    drafts = [
        {
            "id": recorded,
            "version": 2,
            "state": "accepted",
            "activity_id": activity,
            "resolution": {},
        },
        {
            "id": undated,
            "version": 1,
            "state": "open",
            "activity_id": None,
            "resolution": None,
        },
    ]
    first, *later = export_windows(activities, drafts)
    assert first["start"].isoformat() == "2020-03-05"
    assert first["record_count"] == 1
    # The later windows run through today and hold no record.
    assert later
    assert {w["record_count"] for w in later} == {0}
    # The count of original files was inaccurate, so no window carries one.
    assert all(set(w) == {"start", "end", "record_count"} for w in [first, *later])
    assert export_windows([], []) == []


def _open_draft(day):
    from argus.domain.business.contracts.facts import (
        BusinessFacts,
        BusinessResolution,
        Known,
    )

    facts = BusinessFacts(occurred_on=Known(value=day, origin="qr_decoded", source_ids=(uuid4(),)))
    return {
        "id": uuid4(),
        "version": 1,
        "state": "open",
        "activity_id": None,
        "resolution": {"business": BusinessResolution(facts=facts).model_dump(mode="json")},
    }


@pytest.mark.parametrize(
    "day", [date(9999, 12, 31), date(9998, 1, 1), date(2061, 3, 1), date(1, 1, 1)]
)
def test_export_windows_ignore_a_date_the_app_would_not_accept(day):
    from argus.domain.business.ledger import today
    from argus.domain.business.lifecycle import export_windows

    assert export_windows([], [_open_draft(day)]) == []
    recent = today() - timedelta(days=30)
    [window] = export_windows([], [_open_draft(day), _open_draft(recent)])
    assert (window["start"], window["end"]) == (recent, today())


def test_export_windows_keep_a_record_accepted_more_than_ten_years_ago():
    from argus.domain.business.ledger import today
    from argus.domain.business.lifecycle import export_windows

    old = today() - timedelta(days=11 * 366)
    activity = {
        "activity_id": str(uuid4()),
        "occurred_at": f"{old.isoformat()}T12:00:00+00:00",
        "time_zone": "America/Santo_Domingo",
    }
    windows = export_windows([activity], [])
    assert windows[0]["start"] == old
    assert sum(w["record_count"] for w in windows) == 1
