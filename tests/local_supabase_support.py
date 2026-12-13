"""Build local Auth proof gateways through the production dependency factory."""

import os
import secrets
from unittest.mock import patch

from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient


def local_supabase_gateway() -> SupabaseGateway:
    # Keep the local disposable credentials scoped to construction. The production
    # factory supplies all persistent readers, including saved-message freshness.
    with patch.dict(
        os.environ,
        {
            "SUPABASE_URL": os.environ["ARGUS_LOCAL_SUPABASE_URL"],
            "SUPABASE_SERVICE_ROLE_KEY": os.environ["ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY"],
            "SUPABASE_ANON_KEY": os.environ["ARGUS_LOCAL_SUPABASE_ANON_KEY"],
            "DATABASE_URL": os.environ["ARGUS_DISPOSABLE_DATABASE_URL"],
        },
    ):
        return SupabaseGateway.from_env()


ORIGIN = {"origin": "http://localhost:3000"}


def login_local_user(
    client: TestClient, gateway: SupabaseGateway, label: str, created: list[str]
) -> dict[str, str]:
    email = f"fin-{label}-{secrets.token_hex(4)}@example.test"
    password = f"Pw-{secrets.token_urlsafe(18)}"
    user = gateway.client.auth.admin.create_user(
        {"email": email, "password": password, "email_confirm": True}
    )
    assert user.user is not None
    created.append(str(user.user.id))
    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "captcha_token": "local-captcha-proof",
        },
        headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    token = response.json()["session"]["access_token"]
    return {"Authorization": f"Bearer {token}"}
