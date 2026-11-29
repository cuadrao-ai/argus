from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from argus.domain.business.access import GrantedSpace
from argus.domain.business.authority import authorize
from argus.domain.business.contracts.authority import TrustedActor


@dataclass(frozen=True)
class ConsentScope:
    version: int
    purpose: str


RECEIPT_SCOPE = ConsentScope(2, "business_whatsapp_receipt_reading")

LINK_DISCLOSURES = {
    "es-419": (
        "Al vincular tu número, aceptas que la foto o el PDF que envíes se lea con IA "
        "para saber a qué negocio va."
    ),
    "en": (
        "By linking your number, you agree that the photo or PDF you send is read by AI "
        "to find which business it belongs to."
    ),
}


class ConsentError(PermissionError):
    def __init__(self, code: str, status: int = 403) -> None:
        self.code, self.status = code, status
        super().__init__(code)


def link_disclosure(person_id: str, language: str) -> tuple[str, str]:
    notice = LINK_DISCLOSURES[language]
    return notice, digest([person_id, RECEIPT_SCOPE.version, language, notice])


def accepted_link_disclosure(person_id: str, language: str, token: str) -> str:
    notice, current_token = link_disclosure(person_id, language)
    if token != current_token:
        raise ConsentError("whatsapp_consent_disclosure_stale", 409)
    return notice


def matches_link_disclosure(language: str, disclosure: str | None) -> bool:
    return disclosure is not None and disclosure == LINK_DISCLOSURES.get(language)


def require_link_disclosure(language: str, disclosure: str) -> None:
    if not matches_link_disclosure(language, disclosure):
        raise ConsentError("whatsapp_consent_disclosure_stale", 409)


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def record_link_consent(
    connection: Connection,
    *,
    grant: GrantedSpace,
    link_id: UUID,
    sender_hash: bytes,
    language: str,
    disclosure: str,
) -> None:
    """Write the notice accepted at issuance inside the new link's transaction."""
    from argus.domain.ingestion.whatsapp.receipt_consent import receipt_provider_route

    require_link_disclosure(language, disclosure)
    actor = TrustedActor(
        actor_id=UUID(grant.grantee_id),
        space_id=UUID(grant.space_id),
        actor_kind="member",
    )
    auth = authorize(connection, actor, UUID(grant.grant_id))
    auth.require("prepare")
    try:
        route = receipt_provider_route()
    except ValueError:
        # The Business can still have reading on during a routing outage.
        row = connection.execute(
            "select route from public.business_receipt_reading_consents"
            " where space_id=%s and revoked_at is null",
            (grant.space_id,),
        ).fetchone()
        if row is None:
            raise ConsentError("whatsapp_ai_route_unavailable", 503) from None
        route = row[0]
    connection.execute(
        "insert into public.business_whatsapp_ai_consents"
        " (sender_link_id,space_id,owner_id,sender_hash,consenting_actor_id,grant_id,issuer_id,"
        " scope_version,purpose,disclosure,route,route_hash,idempotency_key,input_hash)"
        " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            link_id,
            auth.context.actor.space_id,
            auth.context.actor.actor_id,
            sender_hash,
            auth.context.actor.actor_id,
            auth.context.grant_id,
            auth.provenance.issuer_id,
            RECEIPT_SCOPE.version,
            RECEIPT_SCOPE.purpose,
            disclosure,
            Jsonb(route),
            digest(route),
            str(link_id),
            digest([language, disclosure]),
        ),
    )
