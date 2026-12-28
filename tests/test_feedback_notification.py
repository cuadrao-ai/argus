from __future__ import annotations

import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from email import message_from_string
from unittest.mock import MagicMock, patch

import pytest
from argus.api import feedback_notification
from argus.api import state as api_state
from argus.api.account_access import AllowlistEntry
from argus.api.feedback_notification import (
    FEEDBACK_NOTIFICATION_RECIPIENT,
    build_feedback_notification,
    notify_feedback_submitted,
)
from argus.api.main import app
from argus.api.routers import feedback as feedback_router
from argus.api.schemas import OnboardingState, User
from argus.domain.resend_email import SUPPORT_EMAIL_ADDRESS
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import QuotaExceededError, SupabaseGateway
from fastapi.testclient import TestClient


class _FakeSMTP:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.login_args: tuple[str, str] | None = None
        self.mail_from: str | None = None
        self.recipient: str | None = None
        self.message: str | None = None
        self.data_receipt = b"Queued. resend-message-id"

    def __enter__(self) -> "_FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def login(self, username: str, password: str) -> None:
        self.login_args = (username, password)

    def mail(self, sender: str) -> tuple[int, bytes]:
        self.mail_from = sender
        return 250, b"sender accepted"

    def rcpt(self, recipient: str) -> tuple[int, bytes]:
        self.recipient = recipient
        return 250, b"recipient accepted"

    def data(self, message: str) -> tuple[int, bytes]:
        self.message = message
        return 250, self.data_receipt


client = TestClient(app)

USER_ID = "00000000-0000-4000-8000-00000000fb01"
ACCOUNT_ROUTES = ("memory", "registered")
SIDEBAR_PAYLOAD = {
    "type": "general",
    "message": "La bandeja tarda en abrir.",
    "context": {"surface": "sidebar", "tags": []},
}


@pytest.fixture(autouse=True)
def nothing_sent_yet() -> None:
    feedback_router._minute.reset()


def _profile(email: str | None) -> User:
    now = utcnow()
    return User(
        id=USER_ID,
        email=email,
        username=None,
        display_name=None,
        language="en",
        locale="en-US",
        is_admin=False,
        onboarding=OnboardingState(),
        created_at=now,
        updated_at=now,
    )


@contextmanager
def _feedback_route(
    route: str,
) -> Iterator[tuple[MagicMock | None, dict[str, str]]]:
    """Enter one of the stores where POST /feedback saves a submission."""

    if route == "memory":
        with patch.object(api_state, "supabase_gateway", None):
            yield None, {}
        return

    gateway = MagicMock(spec=SupabaseGateway)
    headers: dict[str, str] = {}
    profile = _profile("person@example.com")
    gateway.get_or_create_mock_user.return_value = profile
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    gateway.get_user.return_value = profile
    with (
        patch.object(api_state, "supabase_gateway", gateway),
    ):
        yield gateway, headers


def _saved(route: str, gateway: MagicMock | None, rows_before: int) -> bool:
    if route == "memory":
        return [row["message"] for row in api_state.store.feedback[rows_before:]] == [
            SIDEBAR_PAYLOAD["message"]
        ]
    assert gateway is not None
    return gateway.create_feedback.call_count == 1


def test_notification_carries_the_submission_with_header_safe_escaped_text() -> None:
    message = "Line one\r\nLine <two> & more " + "x" * 120

    notification = build_feedback_notification(
        feedback_type="general",
        message=message,
        context={
            "source": "feedback_ask",
            "rating": "neutral",
            "tags": ["slow", "style"],
        },
        account_kind="registered",
        language="es-419",
    )

    excerpt = notification.subject.removeprefix("Cuadrao feedback (general): ")
    assert excerpt == " ".join(message.split())[:80]
    assert "\r" not in notification.subject and "\n" not in notification.subject
    for line in (
        "Type: general",
        "Account: registered",
        "Language: es-419",
        message,
        "  source: feedback_ask",
        "  rating: neutral",
        "  tags: slow, style",
    ):
        assert line in notification.plain_text
    assert "Line &lt;two&gt; &amp; more" in notification.html
    assert "<two>" not in notification.html
    assert "—" not in notification.subject + notification.plain_text


def test_search_notification_lists_the_search_by_ids_only() -> None:
    business_id = "5b0c9a1e-3f2d-4e6a-8c7b-1d2e3f4a5b6c"
    expense_id = "4f1c2b8e-7d0a-4c3e-9b1f-2a6d5e8c7b90"
    receipt_id = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"

    notification = build_feedback_notification(
        feedback_type="search",
        message="No sale la factura de enero.",
        context={
            "business_id": business_id,
            "query": "factura enero",
            "scope": "transactions",
            "topic": "missing",
            "records": [
                {"kind": "expenses", "id": expense_id},
                {"kind": "receipts", "id": receipt_id},
            ],
        },
        account_kind="registered",
        language="es-419",
    )

    assert notification.subject == "Cuadrao feedback (search): No sale la factura de enero."
    body = notification.plain_text.split("Context:\n", 1)[1].splitlines()
    assert body == [
        f"  business_id: {business_id}",
        "  query: factura enero",
        "  scope: transactions",
        "  topic: missing",
        "  records:",
        f"    expenses {expense_id}",
        f"    receipts {receipt_id}",
    ]


def test_notification_goes_to_support_through_the_shared_resend_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instances: list[_FakeSMTP] = []

    def _smtp(
        host: str,
        port: int,
        *,
        timeout: float,
        context: ssl.SSLContext,
    ) -> _FakeSMTP:
        instance = _FakeSMTP(host, port, timeout=timeout, context=context)
        instances.append(instance)
        return instance

    monkeypatch.setenv("CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD", "re_test_password")
    monkeypatch.setattr("argus.domain.resend_email.smtplib.SMTP_SSL", _smtp)

    notify_feedback_submitted(
        feedback_type="bug",
        message="Search is slow",
        context={"surface": "chat"},
        account_kind="registered",
        language="en",
    )

    [smtp] = instances
    # The recipient is the API's one support address, the one the access email shows.
    assert (
        FEEDBACK_NOTIFICATION_RECIPIENT
        == SUPPORT_EMAIL_ADDRESS
        == "hola@cuadrao.ai"
    )
    assert (smtp.host, smtp.port) == ("smtp.resend.com", 465)
    assert smtp.login_args == ("resend", "re_test_password")
    assert smtp.mail_from == "no-responder@mail.cuadrao.ai"
    assert smtp.recipient == FEEDBACK_NOTIFICATION_RECIPIENT
    sent = message_from_string(smtp.message or "")
    assert sent["From"] == "Cuadrao <no-responder@mail.cuadrao.ai>"
    assert sent["To"] == FEEDBACK_NOTIFICATION_RECIPIENT
    assert str(sent["Subject"]) == "Cuadrao feedback (bug): Search is slow"
    assert sent["Resend-Idempotency-Key"] is None


@pytest.mark.parametrize("failure", ["missing_credential", "smtp_error"])
def test_a_failed_notification_is_logged_without_the_message_and_never_raised(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    if failure == "smtp_error":
        monkeypatch.setenv("CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD", "re_test_password")
        monkeypatch.setattr(
            "argus.domain.resend_email.smtplib.SMTP_SSL",
            MagicMock(side_effect=OSError("connection refused")),
        )

    with patch.object(feedback_notification.logger, "warning") as warning:
        notify_feedback_submitted(
            feedback_type="general",
            message="words only the founder should read",
            context={"source": "feedback_ask"},
            account_kind="registered",
            language="en",
        )

    warning.assert_called_once()
    assert "words only the founder should read" not in repr(warning.call_args)


@pytest.mark.parametrize("route", ACCOUNT_ROUTES)
def test_each_accepted_submission_schedules_one_notification_of_the_saved_row(
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    notify = MagicMock()
    monkeypatch.setattr("argus.api.routers.feedback.notify_feedback_submitted", notify)
    rows_before = len(api_state.store.feedback)

    with _feedback_route(route) as (gateway, headers):
        response = client.post("/api/v1/feedback", json=SIDEBAR_PAYLOAD, headers=headers)

        assert response.status_code == 200
        assert _saved(route, gateway, rows_before)
    notify.assert_called_once()
    kwargs = notify.call_args.kwargs
    assert kwargs["feedback_type"] == SIDEBAR_PAYLOAD["type"]
    assert kwargs["message"] == SIDEBAR_PAYLOAD["message"]
    assert kwargs["context"] == SIDEBAR_PAYLOAD["context"]
    assert kwargs["account_kind"] == "registered"
    assert "person@example.com" not in repr(kwargs)


@pytest.mark.parametrize("route", ACCOUNT_ROUTES)
def test_a_failed_email_still_saves_the_feedback(
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    sender = MagicMock(side_effect=RuntimeError("Resend SMTP delivery was not accepted."))
    monkeypatch.setattr("argus.api.feedback_notification.send_resend_email", sender)
    rows_before = len(api_state.store.feedback)

    with _feedback_route(route) as (gateway, headers):
        response = client.post("/api/v1/feedback", json=SIDEBAR_PAYLOAD, headers=headers)

        assert response.status_code == 200
        assert response.json() == {"success": True}
        assert _saved(route, gateway, rows_before)
    sender.assert_called_once()


def test_a_rejected_submission_sends_no_notification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notify = MagicMock()
    monkeypatch.setattr("argus.api.routers.feedback.notify_feedback_submitted", notify)

    with _feedback_route("registered") as (gateway, headers):
        assert gateway is not None
        gateway.check_and_increment_usage_limits.side_effect = QuotaExceededError(
            "Quota exceeded for feedback (hour)"
        )
        response = client.post("/api/v1/feedback", json=SIDEBAR_PAYLOAD, headers=headers)

    assert response.status_code == 429
    notify.assert_not_called()
