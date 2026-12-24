from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Literal
from uuid import UUID

from argus.api.schemas import Language
from argus.domain.business.invite_email import _origin

_ARTIFACT = Path(__file__).with_name("access_approval_email.generated.json")
MailVariant = Literal["notice", "approval"]


def render_access_mail(
    variant: MailVariant,
    *,
    email: str,
    language: Language,
    origin: str,
    asset_origin: str,
    request_id: str | None = None,
) -> dict[str, str]:
    if not email or any(character in email for character in "\r\n"):
        raise ValueError("Invalid email")
    app = _origin(origin)
    if variant == "notice":
        link = f"{app}/auth/access-requests/{UUID(request_id or '')}"
    else:
        link = f"{app}/?auth=signup"
    artifact = json.loads(_ARTIFACT.read_text())
    if artifact["schemaVersion"] != 1:
        raise ValueError("Invalid access mail artifact")
    template = (
        artifact["notice"] if variant == "notice" else artifact["approval"][language]
    )
    replacements = {
        artifact["tokens"]["email"]: email,
        artifact["tokens"]["assetOrigin"]: _origin(asset_origin),
        artifact["tokens"][f"{variant}Url"]: link,
    }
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
