"""Approved copy, safe rendering, and action links for access mail."""

import re
from html import escape, unescape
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


@pytest.mark.parametrize(
    "language,subject,paragraphs,button,after",
    [
        (
            "es-419",
            "{name} te invitó a Cuadrao",
            [
                "Hola,",
                "{name} te invitó a Cuadrao, una plataforma para organizar las facturas de uno o varios negocios.",
                "Cuadrao está en acceso anticipado. Para entrar, primero solicita acceso.",
            ],
            "Solicitar acceso",
            "Si no conoces a {name}, ignora este correo.",
        ),
        (
            "en",
            "{name} invited you to Cuadrao",
            [
                "Hi,",
                "{name} invited you to Cuadrao, a platform for organizing invoices for one or more businesses.",
                "Cuadrao is in early access. To get in, request access first.",
            ],
            "Request access",
            "If you don't know {name}, ignore this email.",
        ),
    ],
)
def test_personal_invitation_has_exact_copy_and_opaque_link(language, subject, paragraphs, button, after):
    from argus.domain.access_approval_email import render_personal_invitation

    name, code = fake.name(), str(uuid4())
    mail = render_personal_invitation(
        sender_name=name, language=language, origin=ORIGIN, asset_origin=ASSETS, code=code,
    )
    assert mail["subject"] == subject.format(name=name)
    assert mail["text"].split("\n\n")[:6] == [
        mail["subject"],
        *(line.format(name=name) for line in paragraphs),
        f"{button}\n{ORIGIN}/i/{code}",
        after.format(name=name),
    ]
    visible = unescape(mail["html"])
    for phrase in [mail["subject"], *(line.format(name=name) for line in paragraphs), button, after.format(name=name)]:
        assert phrase in visible
    assert set(re.findall(r'href="([^"]+)"', mail["html"])) == {
        f"{ORIGIN}/i/{code}", "mailto:hola@cuadrao.ai",
    }
    assert ".invalid" not in mail["html"] + mail["text"]
    assert f"{ASSETS}/email/lockup-dark.png" in mail["html"]


def test_credited_notice_adds_inviter_only_when_present():
    from argus.domain.access_approval_email import render_access_mail

    email, request_id, name = fake.email(domain="example.test"), str(uuid4()), fake.name()
    common = dict(email=email, language="en", request_id=request_id, origin=ORIGIN, asset_origin=ASSETS)
    credited = render_access_mail("notice", inviter_name=name, **common)
    uncredited = render_access_mail("notice", **common)
    paragraph = f"Invitación de {name}."
    assert credited["subject"] == uncredited["subject"]
    assert credited["text"] == uncredited["text"].replace(
        f"{email} solicitó acceso a Cuadrao.", f"{email} solicitó acceso a Cuadrao.\n\n{paragraph}"
    )
    assert paragraph in unescape(credited["html"])
    assert "Invitación de" not in uncredited["html"] + uncredited["text"]


def test_personal_invitation_and_credited_notice_escape_names_without_recursive_substitution():
    from argus.domain.access_approval_email import (
        render_access_mail,
        render_personal_invitation,
    )

    name = '<script>alert("x")</script>& __CUADRAO_ACCESS_EMAIL__'
    invitation = render_personal_invitation(
        sender_name=name, language="es-419", origin=ORIGIN, asset_origin=ASSETS, code=str(uuid4()),
    )
    notice = render_access_mail(
        "notice", email=fake.email(domain="example.test"), inviter_name=name, language="es-419",
        request_id=str(uuid4()), origin=ORIGIN, asset_origin=ASSETS,
    )
    for message in (invitation, notice):
        assert name in message["text"]
        assert escape(name, quote=True) in message["html"]
        assert "<script>" not in message["html"]


@pytest.mark.parametrize("name", ["", "   ", "Ana\r\nSubject: Bug"])
def test_personal_mail_refuses_blank_or_multiline_names(name):
    from argus.domain.access_approval_email import (
        render_access_mail,
        render_personal_invitation,
    )

    with pytest.raises(ValueError):
        render_personal_invitation(
            sender_name=name, language="en", origin=ORIGIN, asset_origin=ASSETS, code=str(uuid4()),
        )
    with pytest.raises(ValueError):
        render_access_mail(
            "notice", email=fake.email(domain="example.test"), inviter_name=name, language="en",
            request_id=str(uuid4()), origin=ORIGIN, asset_origin=ASSETS,
        )


@pytest.mark.parametrize(
    "origin,code",
    [
        ("http://app.example.test", str(uuid4())),
        ("https://user:password@app.example.test", str(uuid4())),
        ("https://app.example.test/extra", str(uuid4())),
        (ORIGIN, "../signup"),
    ],
    ids=["insecure-origin", "origin-with-credentials", "origin-with-path", "code-with-path"],
)
def test_personal_invitation_rejects_non_origin_or_non_opaque_code(origin, code):
    from argus.domain.access_approval_email import render_personal_invitation

    with pytest.raises(ValueError):
        render_personal_invitation(
            sender_name=fake.name(), language="en", origin=origin, asset_origin=ASSETS, code=code,
        )
