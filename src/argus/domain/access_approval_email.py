from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from argus.api.schemas import Language
from argus.domain.business.invite_email import _origin

_ARTIFACT = Path(__file__).with_name("access_approval_email.generated.json")
MailVariant = Literal["notice", "approval"]


def _templates() -> dict[str, Any]:
    artifact = json.loads(_ARTIFACT.read_text())
    if artifact["schemaVersion"] != 1:
        raise ValueError("Invalid access mail artifact")
    return artifact


def _single_line_name(name: str) -> str:
    if not name.strip() or any(character in name for character in "\r\n"):
        raise ValueError("Invalid invitation name")
    return name


def _render(
    template: dict[str, str], replacements: dict[str, str]
) -> dict[str, str]:
    pattern = re.compile("|".join(re.escape(token) for token in replacements))

    def substitute(field: str) -> str:
        return pattern.sub(
            lambda match: (
                html.escape(replacements[match[0]], quote=True)
                if field == "html"
                else replacements[match[0]]
            ),
            template[field],
        )

    return {field: substitute(field) for field in ("subject", "html", "text")}


def render_access_mail(
    variant: MailVariant,
    *,
    email: str,
    language: Language,
    origin: str,
    asset_origin: str,
    request_id: str | None = None,
    inviter_name: str | None = None,
) -> dict[str, str]:
    if not email or any(character in email for character in "\r\n"):
        raise ValueError("Invalid email")
    app = _origin(origin)
    if variant == "notice":
        link = f"{app}/auth/access-requests/{UUID(request_id or '')}"
    else:
        link = f"{app}/?auth=signup"
    artifact = _templates()
    replacements = {
        artifact["tokens"]["email"]: email,
        artifact["tokens"]["assetOrigin"]: _origin(asset_origin),
        artifact["tokens"][f"{variant}Url"]: link,
    }
    if variant == "notice":
        if inviter_name is None:
            template = artifact["notice"]
        else:
            template = artifact["creditedNotice"]
            replacements[artifact["tokens"]["name"]] = _single_line_name(inviter_name)
    else:
        template = artifact["approval"][language]
    return _render(template, replacements)


def personal_invitation_link(origin: str, code: str) -> str:
    return f"{_origin(origin)}/i/{UUID(code)}"


def render_personal_invitation(
    *,
    sender_name: str,
    language: Language,
    origin: str,
    asset_origin: str,
    code: str,
) -> dict[str, str]:
    artifact = _templates()
    return _render(
        artifact["invitation"][language],
        {
            artifact["tokens"]["name"]: _single_line_name(sender_name),
            artifact["tokens"]["assetOrigin"]: _origin(asset_origin),
            artifact["tokens"]["invitationUrl"]: personal_invitation_link(origin, code),
        },
    )
