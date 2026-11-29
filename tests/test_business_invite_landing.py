"""The emailed private proof is not the invite identifier."""

from datetime import datetime, timezone
from uuid import uuid4

from argus.domain.business.invite_landing import landing_code, verifies_landing_code


def test_code_is_bound_to_invite_and_its_deadline(monkeypatch) -> None:
    monkeypatch.setenv(
        "CUADRAO_INGESTION_SECRET_KEY", "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE"
    )
    invite, other = str(uuid4()), str(uuid4())
    expiry = datetime(2026, 12, 1, tzinfo=timezone.utc)
    code = landing_code(invite, expiry)
    assert code is not None
    assert verifies_landing_code(code, invite, expiry)
    assert not verifies_landing_code(code, other, expiry)
    assert not verifies_landing_code(code, invite, expiry.replace(day=2))
    assert not verifies_landing_code(invite, invite, expiry)
    monkeypatch.setenv(
        "CUADRAO_INGESTION_SECRET_KEY", "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI"
    )
    assert not verifies_landing_code(code, invite, expiry)
    monkeypatch.delenv("CUADRAO_INGESTION_SECRET_KEY")
    assert landing_code(invite, expiry) is None
    assert not verifies_landing_code(code, invite, expiry)


def test_malformed_proof_is_not_echoed_or_cached_and_rate_limit_precedes_lookup(
    monkeypatch,
) -> None:
    from argus.api import business_invite_landing as edge
    from argus.api.rate_limits import SlidingWindowLimiter
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setattr(edge, "_limiter", SlidingWindowLimiter())
    monkeypatch.setattr(edge, "REQUESTS_PER_WINDOW", 2)

    def never_lookup():
        raise AssertionError("malformed or rate-limited proof reached the database")

    monkeypatch.setattr(edge, "business_access", never_lookup)
    app = FastAPI()
    app.include_router(edge.router)
    with TestClient(app) as client:
        endpoint = "/api/v1/business/invitations/landing"
        invalid = client.post(endpoint, json={"code": "private value"})
        oversized = client.post(endpoint, content=b"x" * 513)
        refused = client.post(
            endpoint, json={"invite_id": str(uuid4()), "code": "a" * 64}
        )
    for reply in (invalid, oversized, refused):
        assert reply.json() == {"state": "unavailable"}
        assert reply.headers["cache-control"] == "no-store"
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0


def test_email_keeps_the_public_id_and_puts_the_private_code_only_in_the_fragment(
    monkeypatch,
) -> None:
    from types import SimpleNamespace
    from urllib.parse import parse_qs, urlsplit

    from argus.domain.business.invite_email import invite_path

    monkeypatch.setenv(
        "CUADRAO_INGESTION_SECRET_KEY", "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE"
    )
    issued = SimpleNamespace(
        id=str(uuid4()),
        expires_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        has_account=False,
    )
    url = urlsplit(invite_path(issued))
    assert url.path == "/biz"
    assert parse_qs(url.query) == {"invite": [issued.id], "auth": ["signup"]}
    assert parse_qs(url.fragment) == {
        "invite_preview": [landing_code(issued.id, issued.expires_at)]
    }
    assert invite_path(issued) == url.geturl()


def test_invitation_data_unavailable_is_not_a_session_verification_failure(
    monkeypatch,
) -> None:
    from argus.api import business_invite_landing as edge
    from argus.api.openapi_compat import customize_openapi_document
    from argus.api.rate_limits import SlidingWindowLimiter
    from argus.domain.business.access import PostgresAccessStore
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from psycopg import OperationalError

    code = "a" * 64
    detail = "a private storage error"
    endpoint = "/api/v1/business/invitations/landing"
    store = PostgresAccessStore.__new__(PostgresAccessStore)

    def unavailable(invite_id: str, proof: str) -> None:
        assert proof == code
        raise OperationalError(detail)

    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setattr(edge, "_limiter", SlidingWindowLimiter())
    monkeypatch.setattr(edge, "business_access", lambda: store)
    monkeypatch.setattr(store, "invitation_landing", unavailable)
    app = FastAPI()
    app.include_router(edge.router)
    with TestClient(app) as client:
        reply = client.post(endpoint, json={"invite_id": str(uuid4()), "code": code})
    assert reply.status_code == 503
    assert reply.headers["cache-control"] == "no-store"
    assert reply.json() == {"state": "unavailable"}

    operation = customize_openapi_document(app.openapi())["paths"][endpoint]["post"]
    assert operation["security"] == []
    assert operation["responses"]["503"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/UnavailableLanding"
    }
