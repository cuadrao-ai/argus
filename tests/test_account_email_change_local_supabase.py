"""Disposable-stack proof for the email-change template."""

from __future__ import annotations

import os
import secrets
from contextlib import suppress
from html import unescape
from typing import Any

import psycopg
import pytest

from supabase import create_client
from tests.local_supabase_support import local_supabase_gateway as _gateway

LOCAL_URL = os.getenv("ARGUS_LOCAL_SUPABASE_URL", "").strip()
LOCAL_ANON_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_ANON_KEY", "").strip()
LOCAL_SERVICE_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY", "").strip()
LOCAL_DATABASE_URL = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
LOCAL_MAILPIT_URL = os.getenv("ARGUS_LOCAL_MAILPIT_URL", "").strip()
LOCAL_AUTH_CONFIRMATIONS = (
    os.getenv("ARGUS_LOCAL_AUTH_EMAIL_CONFIRMATIONS_ENABLED", "").strip().lower()
    == "true"
)

pytestmark = pytest.mark.skipif(
    not all((LOCAL_URL, LOCAL_ANON_KEY, LOCAL_SERVICE_KEY, LOCAL_DATABASE_URL)),
    reason="local Supabase Auth proof is not configured",
)


def _mailpit_messages() -> list[dict[str, Any]]:
    import httpx

    response = httpx.get(f"{LOCAL_MAILPIT_URL}/api/v1/messages", timeout=10)
    response.raise_for_status()
    payload = response.json()
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise AssertionError("Mailpit returned an unexpected message list.")
    return [dict(message) for message in messages]


def _mailpit_message_for(email: str) -> dict[str, Any]:
    import httpx

    normalized = email.casefold()
    summaries = _mailpit_messages()
    summary = next(
        (
            message
            for message in summaries
            if any(
                str(recipient.get("Address") or "").casefold() == normalized
                for recipient in message.get("To") or []
            )
        ),
        None,
    )
    if summary is None:
        raise AssertionError(f"Mailpit has no message for {email}.")
    response = httpx.get(
        f"{LOCAL_MAILPIT_URL}/api/v1/message/{summary['ID']}", timeout=10
    )
    response.raise_for_status()
    return dict(response.json())


def _auth_audit_actions_for_user(user_id: str) -> list[str]:
    """Return Auth actions whether GoTrue records the user as actor or subject."""
    with psycopg.connect(LOCAL_DATABASE_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "select payload ->> 'action' from auth.audit_log_entries "
                "where payload ->> 'actor_id' = %s "
                "or payload -> 'traits' ->> 'user_id' = %s "
                "order by created_at",
                (user_id, user_id),
            )
            return [str(row[0]) for row in cursor.fetchall()]


@pytest.mark.skipif(
    not (LOCAL_MAILPIT_URL and LOCAL_AUTH_CONFIRMATIONS),
    reason="local Supabase email-change proof is not configured",
)
def test_email_change_sends_the_confirmation_template_to_the_new_address() -> None:
    import httpx

    gateway = _gateway()
    old_email = f"old-address-{secrets.token_hex(6)}@example.test"
    new_email = f"new-address-{secrets.token_hex(6)}@example.test"
    password = f"Email-change-{secrets.token_urlsafe(18)}"
    user_id: str | None = None
    try:
        created = gateway.client.auth.admin.create_user(
            {
                "email": old_email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"language": "es-419"},
            }
        )
        assert created.user is not None
        user_id = str(created.user.id)
        auth_client = create_client(LOCAL_URL, LOCAL_ANON_KEY)
        signed_in = auth_client.auth.sign_in_with_password(
            {"email": old_email, "password": password}
        )
        assert signed_in.session is not None

        updated = auth_client.auth.update_user({"email": new_email})
        assert updated.user is not None
        message = _mailpit_message_for(new_email)
        message_text = unescape(str(message.get("Text") or ""))
        assert message["Subject"] == "Confirma tu nuevo correo"
        assert [recipient["Address"] for recipient in message["To"]] == [new_email]
        assert "Confirmar mi correo" in message_text
        assert "type=email_change" in message_text

        audit_actions = _auth_audit_actions_for_user(user_id)
        assert "user_modified" in audit_actions
        auth_logs = httpx.get(f"{LOCAL_MAILPIT_URL}/api/v1/messages", timeout=10)
        assert auth_logs.status_code == 200
    finally:
        if user_id:
            with suppress(Exception):
                gateway.delete_auth_user(user_id)
