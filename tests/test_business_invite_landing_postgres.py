"""Signed-out proof can only read the one live invitation it names."""

from uuid import uuid4

import psycopg
import pytest
from argus.api import business_invite_landing as edge
from argus.api.business_invite_landing import router
from argus.api.rate_limits import SlidingWindowLimiter
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.invite_landing import landing_code
from argus.domain.business.roles import BusinessRole
from argus.domain.business.spaces import PostgresSpaceStore
from faker import Faker
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")
fake = Faker()
ENDPOINT = "/api/v1/business/invitations/landing"


@pytest.fixture
def landing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv(
        "CUADRAO_INGESTION_SECRET_KEY", "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE"
    )
    monkeypatch.setattr(edge, "_limiter", SlidingWindowLimiter())
    with psycopg.connect(shared.DSN) as db, ConnectionPool(shared.DSN) as pool:
        people = shared._create_users(
            db, ("owner-a", False), ("owner-b", False), ("invitee", False)
        )
        owners = (people["owner-a"], people["owner-b"])
        owner_names = [fake.name(), fake.name()]
        invitee_email = db.execute(
            "update auth.users set email_confirmed_at=now() where id=%s returning email",
            (people["invitee"],),
        ).fetchone()[0]
        for owner, name in zip(owners, owner_names, strict=True):
            db.execute(
                "update public.profiles set display_name=%s where id=%s",
                (name, owner),
            )
        db.commit()
        try:
            access, spaces = PostgresAccessStore(pool), PostgresSpaceStore(pool)
            monkeypatch.setattr(edge, "business_access", lambda: access)
            records = []
            for i, (owner, inviter_name) in enumerate(
                zip(owners, owner_names, strict=True)
            ):
                business, _ = spaces.create(owner, fake.company())
                email = invitee_email if i == 0 else fake.unique.safe_email()
                _, listed = access.give(business.id, owner, email, BusinessRole.EDITOR)
                (invite,) = listed.invites
                code = landing_code(invite.id, invite.expires_at)
                assert code
                records.append((business, owner, inviter_name, email, invite, code))
            app = FastAPI()
            app.include_router(router)
            with TestClient(app) as client:
                yield client, db, access, records
        finally:
            shared._delete_users(db, people)


def test_only_the_matching_private_proof_reads_four_facts_and_deadline(landing) -> None:
    client, db, _, records = landing
    business, _, inviter_name, email, invite, code = records[0]
    reply = client.post(ENDPOINT, json={"invite_id": invite.id, "code": code})
    assert reply.status_code == 200
    assert reply.json() == {
        "business_name": business.name,
        "inviter_name": inviter_name,
        "role": "editor",
        "state": "pending",
        "expires_at": invite.expires_at.isoformat(),
    }
    assert email not in reply.text
    assert code not in reply.text
    assert reply.headers["cache-control"] == "no-store"
    for candidate, proof in (
        (records[1][4].id, code),
        (invite.id, records[1][5]),
        (str(uuid4()), code),
        (invite.id, invite.id),
    ):
        denied = client.post(ENDPOINT, json={"invite_id": candidate, "code": proof})
        assert denied.json() == {"state": "unavailable"}
        assert denied.headers["cache-control"] == "no-store"
    assert db.execute(
        "select has_table_privilege('anon','public.business_access_invites','SELECT')"
    ).fetchone() == (False,)


@pytest.mark.parametrize("outcome", ["expired", "revoked", "accepted", "closed"])
def test_non_live_invitation_reveals_no_private_metadata(landing, outcome: str) -> None:
    client, db, access, records = landing
    business, owner, _, _, invite, code = records[0]
    if outcome == "expired":
        # Sign the exact already-expired deadline to prove the live-row rule,
        # independently of the code binding to the timestamp.
        expired = db.execute(
            "update public.business_access_invites"
            " set created_at=now()-interval '2 days',expires_at=now()-interval '1 day'"
            " where id=%s returning expires_at",
            (invite.id,),
        ).fetchone()[0]
        code = landing_code(invite.id, expired)
    elif outcome == "revoked":
        assert access.revoke_invite(business.id, owner, invite.id)
    elif outcome == "accepted":
        db.execute(
            "update public.business_access_invites set accepted_at=now() where id=%s",
            (invite.id,),
        )
    else:
        db.execute("update public.spaces set closed_at=now() where id=%s", (business.id,))
    db.commit()
    denied = client.post(ENDPOINT, json={"invite_id": invite.id, "code": code})
    assert denied.json() == {"state": "unavailable"}
    assert denied.headers["cache-control"] == "no-store"


def test_old_signed_in_acceptance_never_uses_the_preview_key(
    landing, monkeypatch
) -> None:
    client, db, access, records = landing
    business, _, _, email, invite, code = records[0]
    user = db.execute(
        "select id::text from auth.users where email=%s", (email,)
    ).fetchone()[0]
    monkeypatch.delenv("CUADRAO_INGESTION_SECRET_KEY")
    assert client.post(ENDPOINT, json={"invite_id": invite.id, "code": code}).json() == {
        "state": "unavailable"
    }
    assert access.accept_invite(user, business.id, invite.id)
