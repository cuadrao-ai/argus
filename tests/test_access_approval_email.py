"""Approved copy, safe rendering, and action links for access mail."""

import re
from uuid import uuid4

import pytest
from faker import Faker

fake = Faker()
ORIGIN = "https://app.example.test"
ASSETS = "https://assets.example.test"


@pytest.mark.parametrize(
    "language,subject,paragraph,button",
    [
        ("es-419", "Ya tienes acceso a Cuadrao", "Crea tu cuenta con este correo:", "Crear cuenta"),
        ("en", "You now have access to Cuadrao", "Create your account with this email:", "Create account"),
    ],
)
def test_approved_mail_has_exact_language_and_signup_url(language, subject, paragraph, button):
    from argus.domain.access_approval_email import render_access_mail

    email = fake.email(domain="example.test")
    mail = render_access_mail(
        "approval", email=email, language=language, origin=ORIGIN, asset_origin=ASSETS,
    )
    assert mail["subject"] == subject
    assert f"{paragraph} {email}." in mail["text"]
    assert f"{button}\n{ORIGIN}/?auth=signup" in mail["text"]
    assert ".invalid" not in mail["html"] + mail["text"]
    assert f"{ASSETS}/email/lockup-dark.png" in mail["html"]


def test_notice_link_carries_only_the_opaque_request_id():
    from argus.domain.access_approval_email import render_access_mail

    email, request_id = fake.email(domain="example.test"), str(uuid4())
    mail = render_access_mail(
        "notice", email=email, language="en", request_id=request_id,
        origin=ORIGIN, asset_origin=ASSETS,
    )
    assert mail["subject"] == f"Nueva solicitud de acceso: {email}"
    assert f"{email} solicitó acceso a Cuadrao." in mail["text"]
    assert f"Aprobar acceso\n{ORIGIN}/auth/access-requests/{request_id}" in mail["text"]
    assert all(email not in href for href in re.findall(r'href="([^"]+)"', mail["html"]))
