"""An accept as the web sends it once the person confirmed: it names every
Listos gap the dossier shows. A record with no gap names none."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from argus.domain.business.contracts.actions import ApproveExpense
from argus.domain.business.contracts.authority import TrustedActor

if TYPE_CHECKING:
    from argus.domain.business.actions import BusinessActions
    from argus.domain.business.authority import ActionContext
    from argus.domain.business.roles import BusinessRole
    from psycopg_pool import ConnectionPool


def legacy_promotion_invite(
    pool: ConnectionPool, grant_id: str, issuer_id: str, role: BusinessRole
) -> str:
    """Seed an invitation issued before role changes applied directly to the grant."""
    with pool.connection() as db:
        return db.execute(
            "insert into public.business_access_invites"
            " (space_id,issuer_id,email,requested_role,recipient_id,target_grant_id,target_version)"
            " select g.space_id,%s,lower(u.email),%s,g.grantee_id,g.id,g.membership_version"
            " from public.business_client_grants g join auth.users u on u.id=g.grantee_id"
            " where g.id=%s returning id::text",
            (issuer_id, role.value, grant_id),
        ).fetchone()[0]


def grant_member(
    service: BusinessActions, owner: ActionContext, member_id: str, role: str
) -> ActionContext:
    with service.authority.pool.connection() as db:
        db.execute(
            "insert into public.business_client_grants(space_id,grantee_id,issuer_id,business_role)"
            " values (%s,%s,%s,%s)",
            (owner.actor.space_id, member_id, owner.actor.actor_id, role),
        )
    return service.resolve_actor(
        TrustedActor(actor_id=member_id, actor_kind="member", space_id=owner.actor.space_id)
    )


def seen_gaps(service, context, draft_id: UUID | str) -> tuple[str, ...]:  # noqa: ANN001
    return service.dossier(context, UUID(str(draft_id))).listo_gaps


def expense_accept(service, context, draft_id, version: int = 1) -> ApproveExpense:  # noqa: ANN001
    return ApproveExpense(
        version=version,
        action="record_expense",
        accept_gaps=seen_gaps(service, context, draft_id),
    )


#: The gaps each accept named, by its URL and version. A replay is the same
#: request, so it names what the person saw then, not what the record shows now.
_NAMED: dict[tuple[str, int], list[str] | None] = {}


def accept(client, url: str, *, json: dict, headers: dict):  # noqa: ANN001, ANN201
    """POST the accept at ``url``, naming the gaps its draft shows this caller.
    A caller who cannot read the dossier names none."""

    request = (url, json["version"])
    if request not in _NAMED:
        dossier = client.get(f"{url.removesuffix('/approve')}/dossier", headers=headers)
        seen = dossier.json().get("listo_gaps") if dossier.status_code == 200 else None
        _NAMED.setdefault(request, seen)
    gaps = _NAMED[request]
    body = {**json, "accept_gaps": gaps} if gaps else json
    return client.post(url, json=body, headers=headers)


def accepting(dossier: dict, action: str) -> dict:
    """The accept body for the dossier a person has open: its version, and
    every gap it lists."""

    gaps = dossier.get("listo_gaps")
    named = {"accept_gaps": gaps} if gaps else {}
    return {"version": dossier["version"], "action": action, **named}
