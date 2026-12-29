from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from argus.domain.account_facts import ACCOUNT_CLOSED_BY, account_open_sql
from argus.domain.business.contracts.actions import Refused
from argus.domain.business.contracts.authority import (
    ActorProvenance,
    Capability,
    TrustedActor,
)
from argus.domain.business.contracts.dgii import TaxId
from argus.domain.business.country import DEFAULT_COUNTRY
from argus.domain.business.roles import ROLE_PERMISSIONS, BusinessRole, Permission
from argus.domain.owner_scope import BusinessSpace
from argus.domain.request_reads import keeps


class ActionError(Exception):
    def __init__(
        self,
        outcome: str,
        code: str,
        existing_record_id: UUID | None = None,
        gaps: tuple[str, ...] = (),
        *,
        confirmable: tuple[str, ...] = (),
        context: dict[str, str] | None = None,
    ) -> None:
        self.result = Refused(
            outcome=outcome,
            code=code,
            existing_record_id=existing_record_id,
            gaps=gaps,
            confirmable=confirmable,
            context=context,
        )
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ActionContext:
    actor: TrustedActor
    grant_id: UUID
    owner_id: str
    space_name: str
    current_owner_id: str
    business_role: BusinessRole = BusinessRole.OWNER
    #: The Business's country, as its spaces row says.
    country: str = DEFAULT_COUNTRY
    #: The Business's RNC or cédula when its access was proved. A transaction
    #: that then writes the number reads it with ``mutations.business_tax_id``.
    business_tax_id: str | None = None

    @property
    def is_current_owner(self) -> bool:
        return self.business_role == BusinessRole.OWNER

    @property
    def permissions(self) -> frozenset[Permission]:
        permissions = ROLE_PERMISSIONS[self.business_role]
        if self.actor.actor_kind != "member":
            return permissions & {"read", "prepare"}
        return permissions

    @property
    def scope(self) -> BusinessSpace:
        return BusinessSpace(str(self.actor.space_id))


@dataclass(frozen=True)
class Authorization:
    context: ActionContext
    provenance: ActorProvenance
    capabilities: frozenset[Capability]
    permissions: frozenset[Permission]
    #: The grant has an end time, so a transaction that began under it checks
    #: it again before it commits.
    expires: bool = False

    def require(self, capability: Permission) -> None:
        if capability not in self.permissions:
            raise ActionError("permission_denied", "business_permission_denied")


ProofKey = tuple[UUID, str, UUID, UUID | None]


class _RequestProofs:
    """The authority each caller proved in one request, by actor and grant.
    A task or thread that copied the request's context still holds this
    object after the request ends, so ending it drops every proof and keeps
    none made later: that work proves authority in every transaction."""

    def __init__(self) -> None:
        self._by_key: dict[ProofKey, Authorization] | None = {}

    def get(self, key: ProofKey) -> Authorization | None:
        return None if self._by_key is None else self._by_key.get(key)

    def keep(self, key: ProofKey, proof: Authorization) -> None:
        if self._by_key is not None:
            self._by_key[key] = proof

    def end(self) -> None:
        self._by_key = None


#: Unset outside a request, so workers prove authority in every transaction.
_request_proofs: ContextVar[_RequestProofs | None] = ContextVar(
    "business_request_proofs", default=None
)


@contextmanager
def request_authority() -> Iterator[None]:
    """One request, which keeps each authority it proves until it ends: a
    ``reading`` in it trusts that proof, and a ``transaction`` proves it again."""

    proofs = _RequestProofs()
    token = _request_proofs.set(proofs)
    try:
        yield
    finally:
        proofs.end()
        _request_proofs.reset(token)


def _proof_key(actor: TrustedActor, grant_id: UUID | None) -> ProofKey:
    return (actor.actor_id, actor.actor_kind, actor.space_id, grant_id)


def proven(actor: TrustedActor, grant_id: UUID | None) -> Authorization | None:
    """This request's proof for the actor through the grant, if it made one."""

    proofs = _request_proofs.get()
    return None if proofs is None else proofs.get(_proof_key(actor, grant_id))


def _still_proven(actor: TrustedActor, grant_id: UUID | None) -> Authorization | None:
    """The proof a request that only reads already made, unless its grant has
    an end time that may pass. A request that may write proves it again."""

    live = proven(actor, grant_id) if keeps() else None
    return None if live is None or live.expires else live


_LIVE_AUTHORITY = f"""select g.id, g.issuer_id, g.capabilities, g.business_role,
                g.expires_at is not null as expires,
                s.created_by::text as owner_id, s.current_owner_id::text, s.name, s.country, g.space_id,
                s.business_tax_id_type, s.business_rnc
            from public.business_client_grants g
            join public.spaces s on s.id=g.space_id
            join auth.users u on u.id=g.grantee_id
            where g.grantee_id=%s and g.revoked_at is null
                and (g.expires_at is null or g.expires_at > clock_timestamp())
                and 'read'=any(g.capabilities)
                and s.kind='business' and s.closed_at is null
                and {ACCOUNT_CLOSED_BY["anonymous"]}=false"""
_GRANT_ORDER = "order by cardinality(g.capabilities) desc, g.created_at, g.id"


def authorize(
    connection: Connection,
    actor: TrustedActor,
    grant_id: UUID | None = None,
    *,
    held: bool = True,
) -> Authorization:
    """The actor's live grant. ``held`` locks the grant and the space until
    the transaction ends, so a write commits before any revocation. A
    snapshot read passes false: its proof and its rows are of one instant."""

    if held:
        connection.execute(
            "select id from public.spaces where id=%s for share", (actor.space_id,)
        )
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            _LIVE_AUTHORITY
            + " and g.space_id=%s and (%s::uuid is null or g.id=%s) "
            + _GRANT_ORDER
            + " limit 1"
            + (" for share of g, s" if held else ""),
            (actor.actor_id, actor.space_id, grant_id, grant_id),
        )
        row = cursor.fetchone()
    if row is None:
        from argus.domain.business.access import PostgresAccessStore

        if connection.execute(
            PostgresAccessStore._CLOSED
            + " and g.space_id=%s and (%s::uuid is null or g.id=%s)",
            (actor.actor_id, actor.space_id, grant_id, grant_id),
        ).fetchone():
            # The close paused this grant; it was not removed.
            raise ActionError("permission_denied", "business_closed")
        raise ActionError("not_found", "business_record_not_found")
    return _authorization(actor, grant_id, row)


def member_authorizations(
    connection: Connection, person_id: str
) -> dict[str, tuple[Authorization, TaxId | None]]:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            _LIVE_AUTHORITY
            + f" and {account_open_sql('%s')}"
            + " order by (s.current_owner_id=%s::uuid and s.business_legacy_default) desc,"
              " s.name, g.space_id, cardinality(g.capabilities) desc, g.created_at, g.id"
              " for share of g,s",
            (person_id, person_id, person_id),
        )
        found = {}
        for row in cursor:
            space = str(row["space_id"])
            if space not in found:
                actor = TrustedActor(actor_id=person_id, actor_kind="member", space_id=space)
                tax_id = (
                    TaxId(type=row["business_tax_id_type"], value=row["business_rnc"])
                    if row["business_rnc"] is not None else None
                )
                found[space] = _authorization(actor, None, row), tax_id
        return found


def _authorization(actor: TrustedActor, grant_id: UUID | None, row: dict) -> Authorization:
    context = ActionContext(
        actor,
        row["id"],
        row["owner_id"],
        row["name"],
        row["current_owner_id"],
        BusinessRole(row["business_role"]),
        row["country"],
        row["business_rnc"],
    )
    permissions = context.permissions
    proof = Authorization(
        context=context,
        provenance=ActorProvenance(
            actor_id=actor.actor_id,
            actor_kind=actor.actor_kind,
            grant_id=row["id"],
            issuer_id=row["issuer_id"],
        ),
        capabilities=permissions & {"read", "prepare", "approve"},
        permissions=permissions,
        expires=row["expires"],
    )
    proofs = _request_proofs.get()
    if proofs is not None:
        proofs.keep(_proof_key(actor, grant_id), proof)
        proofs.keep(_proof_key(actor, row["id"]), proof)
    return proof


class BusinessAuthority:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def resolve_actor(
        self, actor: TrustedActor, *, grant_id: UUID | None = None
    ) -> ActionContext:
        """The context the actor works in. A request that only reads and
        already proved it answers from that proof, as its ``reading`` does."""

        live = _still_proven(actor, grant_id)
        if live is not None:
            return live.context
        with self.pool.connection() as connection, connection.transaction():
            return authorize(connection, actor, grant_id).context

    def for_record(
        self,
        actor_id: UUID,
        record_id: UUID,
        *,
        receipt: bool,
        space_id: UUID | str | None = None,
        grant_id: UUID | None = None,
    ) -> ActionContext:
        """The context a record is read in. Pinned to the Business the caller
        is working in (``space_id``, through ``grant_id``), a record of another
        Business is missing, not forbidden: an id reveals nothing."""

        table = "financial_source_connections" if receipt else "financial_import_events"
        with self.pool.connection() as connection, connection.transaction():
            row = connection.execute(
                sql.SQL("select owner_space_id from public.{} where id=%s").format(
                    sql.Identifier(table)
                ),
                (record_id,),
            ).fetchone()
            if row is None or row[0] is None:
                raise ActionError("not_found", "business_record_not_found")
            if space_id is not None and str(row[0]) != str(space_id):
                raise ActionError("not_found", "business_record_not_found")
            actor = TrustedActor(actor_id=actor_id, actor_kind="member", space_id=row[0])
            live = _still_proven(actor, grant_id)
            return (live or authorize(connection, actor, grant_id)).context
