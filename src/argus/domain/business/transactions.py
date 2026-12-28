from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from loguru import logger
from psycopg import Connection, Pipeline
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from argus.domain.business.authority import (
    ActionContext,
    ActionError,
    Authorization,
    BusinessAuthority,
    authorize,
    proven,
)
from argus.domain.business.contracts.activity import UploadChannel
from argus.domain.business.contracts.authority import Capability, TrustedActor
from argus.domain.business.contracts.recovery import SenderLease
from argus.domain.business.transactions_legacy import LegacyImportTransaction
from argus.domain.ingestion.reconcile.store_postgres import _PostgresTx, rows_on
from argus.domain.owner_scope import OwnerScope
from argus.domain.postgres_connection import BorrowedConnection
from argus.domain.request_reads import writing


@dataclass
class ActionTransaction:
    connection: Connection
    authorization: Authorization
    imports: _PostgresTx
    #: One snapshot, in which the database refuses writes and row locks.
    read_only: bool = False
    #: Set when its statements travel together (``transaction_as``).
    pipeline: Pipeline | None = None

    @property
    def context(self) -> ActionContext:
        return self.authorization.context

    def rows(self, statement: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return rows_on(self.connection, self.pipeline, statement, params)

    def ask(
        self, statement: str, params: tuple[Any, ...] = ()
    ) -> Callable[[], list[dict[str, Any]]]:
        """Send a statement now and read its rows later, through what it
        returns. Where statements travel together it leaves with the next
        one whose answer is read, so both cost one round trip."""

        cursor = self.connection.cursor(row_factory=dict_row)
        cursor.execute(statement, params)

        def rows() -> list[dict[str, Any]]:
            if self.pipeline is not None and cursor.pgresult is None:
                self.pipeline.sync()
            return list(cursor.fetchall()) if cursor.description else []

        return rows


def check_lease(
    connection: Connection, context: ActionContext, lease: SenderLease
) -> None:
    if lease.space_id != context.actor.space_id:
        raise ActionError("not_found", "business_record_not_found")
    found = connection.execute(
        "select 1 from public.business_sender_leases"
        " where space_id=%s and sender_hash=%s and holder=%s and fence=%s"
        " and lease_until > clock_timestamp() for share",
        (lease.space_id, lease.sender_hash, lease.holder, lease.fence),
    ).fetchone()
    if not found:
        raise ActionError("permission_denied", "business_sender_lease_lost")


def lock_owner(connection: Connection, owner_id: str) -> None:
    """Hold the Business's one owner lock, alone, until the transaction ends.
    Only a save takes it: every write of the owner's records, and the export
    that freezes them, so no two of them interleave. A read never takes it
    and never waits for it (``reading``)."""

    connection.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"financial_import:{owner_id}",),
    )


#: A read's first statement. Its next one takes the snapshot.
SNAPSHOT = "set transaction isolation level repeatable read, read only"


@dataclass(frozen=True)
class Acting:
    """Who a write acts as, before the write proves it."""

    actor: TrustedActor
    grant_id: UUID | None
    owner_id: str


@contextmanager
def transaction(
    authority: BusinessAuthority,
    context: ActionContext,
    capability: Capability = "read",
    lease: SenderLease | None = None,
) -> Iterator[ActionTransaction]:
    """Proves the caller's authority at the start, under share locks on the
    grant and the space that hold until the commit, so no revocation lands in
    between. Only an end time can pass meanwhile: a grant with one is proved
    again before the commit."""

    acting = Acting(context.actor, context.grant_id, context.owner_id)
    with transaction_as(authority, lambda _: acting, capability, lease) as tx:
        yield tx


@contextmanager
def transaction_as(
    authority: BusinessAuthority,
    named: Callable[[Connection], Acting],
    capability: Capability,
    lease: SenderLease | None = None,
    *,
    together: bool = False,
) -> Iterator[ActionTransaction]:
    """``transaction`` for whoever ``named`` reads on its connection, before
    the owner lock. ``together`` sends its statements on a pipeline
    (``rows_on``), so only a read answer costs a round trip. The statements
    and their order stay the same."""

    if _shared.get() is not None:
        # It would borrow a second connection, and the open snapshot would
        # never show what it saved.
        raise RuntimeError("a Business write inside shared_reading")
    with ExitStack() as stack:
        stack.enter_context(writing())
        connection = stack.enter_context(authority.pool.connection())
        pipeline = None
        if together:
            pipeline = stack.enter_context(_together(connection))
        else:
            stack.enter_context(connection.transaction())
        acting = named(connection)
        lock_owner(connection, acting.owner_id)
        live = authorize(connection, acting.actor, acting.grant_id)
        if live.context.owner_id != acting.owner_id:
            raise ActionError("not_found", "business_record_not_found")
        live.require(capability)
        if lease is not None:
            check_lease(connection, live.context, lease)
        yield ActionTransaction(
            connection,
            live,
            _PostgresTx(connection, acting.owner_id, live.context.scope, pipeline),
            pipeline=pipeline,
        )
        if lease is not None:
            check_lease(connection, live.context, lease)
        if live.expires:
            authorize(connection, acting.actor, acting.grant_id).require(capability)


#: The savepoint of a write that travels together inside a caller's transaction.
_MARK = "business_write"


@contextmanager
def _together(connection: Connection) -> Iterator[Pipeline]:
    """One transaction whose statements travel on a pipeline. The pipeline
    ends, with every statement answered, before the transaction commits or
    rolls back: a failed statement makes the database skip what a pipeline
    sends after it."""

    if connection.info.transaction_status == TransactionStatus.IDLE:
        with connection.transaction(), connection.pipeline() as pipeline:
            yield pipeline
        return
    # Inside a caller's transaction the savepoint travels too: the driver's
    # own waits for an answer three times on a pipeline.
    try:
        with connection.pipeline() as pipeline:
            connection.execute(f"savepoint {_MARK}")
            yield pipeline
            connection.execute(f"release savepoint {_MARK}")
    except BaseException:
        try:
            connection.execute(
                f"rollback to savepoint {_MARK}; release savepoint {_MARK}"
            )
        except Exception as error:
            logger.warning(
                "business_write_rollback_failed failure_mode={}", type(error).__name__
            )
        raise


@contextmanager
def capture_transaction(connection: Connection, context: ActionContext) -> Iterator[ActionTransaction]:
    """Reauthorize the upload before its custody callback and again before commit."""
    lock_owner(connection, context.owner_id)
    live = authorize(connection, context.actor, context.grant_id)
    live.require("prepare")
    if live.context.owner_id != context.owner_id:
        raise ActionError("not_found", "business_record_not_found")
    yield ActionTransaction(connection, live, _PostgresTx(connection, context.owner_id, context.scope))
    authorize(connection, context.actor, context.grant_id).require("prepare")


def trusted(context: ActionContext) -> Authorization | None:
    """The proof a ``reading`` of ``context`` trusts without proving it again:
    the one this request already made, unless its grant has an end time."""

    live = proven(context.actor, context.grant_id)
    if live is None or live.expires:
        return None
    if live.context.owner_id != context.owner_id:
        raise ActionError("not_found", "business_record_not_found")
    live.require("read")
    return live


@contextmanager
def reading(
    authority: BusinessAuthority, context: ActionContext
) -> Iterator[ActionTransaction]:
    """A read: one snapshot of committed data that refuses writes and row
    locks, with no owner lock. It trusts the request's proof of authority, or
    proves it inside the snapshot, and a grant's end time again when it ends.
    Inside ``shared_reading`` of the same Business, or on a lent transaction,
    it is that transaction."""

    shared = _shared.get()
    if shared is not None and _same_business(shared.context, context):
        yield shared
        return
    if isinstance(authority.pool, BorrowedConnection):
        with transaction(authority, context) as tx:
            yield tx
        return
    live = trusted(context)
    with authority.pool.connection() as connection, connection.transaction():
        connection.execute(SNAPSHOT)
        if live is None:
            live = _prove(connection, context)
        yield ActionTransaction(
            connection,
            live,
            _PostgresTx(connection, context.owner_id, context.scope),
            read_only=True,
        )
        if live.expires:
            _prove(connection, context)


def _prove(connection: Connection, context: ActionContext) -> Authorization:
    """The read's authority, proved in its own snapshot."""

    live = authorize(connection, context.actor, context.grant_id, held=False)
    if live.context.owner_id != context.owner_id:
        raise ActionError("not_found", "business_record_not_found")
    live.require("read")
    return live


def _same_business(held: ActionContext, asked: ActionContext) -> bool:
    """The same person through the same grant; the actor names the Business."""

    return (held.actor, held.grant_id) == (asked.actor, asked.grant_id)


#: The read transaction this request's thread holds open in ``shared_reading``.
_shared: ContextVar[ActionTransaction | None] = ContextVar(
    "business_shared_reading", default=None
)


@contextmanager
def shared_reading(
    authority: BusinessAuthority, context: ActionContext
) -> Iterator[ActionTransaction]:
    """One ``reading`` that every ``reading`` of the same Business inside it
    joins: one transaction, one snapshot, one commit. Nothing inside may
    borrow another connection from the pool, or start a ``transaction``."""

    with reading(authority, context) as tx:
        token = _shared.set(tx)
        try:
            yield tx
        finally:
            _shared.reset(token)


def one_read(store: object) -> AbstractContextManager[ActionTransaction | None]:
    """``shared_reading`` of the Business an import store is bound to. The
    in-memory app has no transaction to share."""

    if isinstance(store, GrantImportStore):
        return shared_reading(store.authority, store.context)
    return nullcontext()


LegacyAction = Literal["receipt_upload", "receipt_review", "receipt_confirm"]


class GrantImportStore:
    def __init__(
        self,
        authority: BusinessAuthority,
        context: ActionContext,
        capability: Capability,
        action: LegacyAction | None = None,
        request_key: str | None = None,
    ) -> None:
        self.authority = authority
        self.context = context
        self.capability = capability
        # The name of the legacy write this request makes (receipt_review,
        # receipt_confirm), so the write leaves a ledger row naming the grant
        # it ran under and for whom, in the same transaction; the request key
        # keeps a replay to one row and gives a second write its own.
        self.action = action
        self.request_key = request_key

    @contextmanager
    def transaction(self, user_id: str, *, scope: OwnerScope) -> Iterator[_PostgresTx]:
        if user_id != self.context.owner_id or scope != self.context.scope:
            raise ActionError("not_found", "business_record_not_found")
        with transaction(self.authority, self.context, self.capability) as tx:
            legacy = LegacyImportTransaction(
                tx.connection, tx.context.owner_id, tx.context.scope
            )
            yield legacy
            legacy.verify_links()
            if self.action and (legacy.changed_events or legacy.changed_connections):
                record_legacy_action(
                    tx.connection,
                    tx.authorization,
                    self.action,
                    sorted(legacy.changed_events) + sorted(legacy.changed_connections),
                    self.request_key,
                )

    @contextmanager
    def reading(self, user_id: str, *, scope: OwnerScope) -> Iterator[_PostgresTx]:
        if user_id != self.context.owner_id or scope != self.context.scope:
            raise ActionError("not_found", "business_record_not_found")
        with reading(self.authority, self.context) as tx:
            yield _PostgresTx(tx.connection, tx.context.owner_id, tx.context.scope)


def record_legacy_action(
    connection: Connection,
    live: Authorization,
    action: LegacyAction,
    subjects: list[str],
    request_key: str | None = None,
    channel: UploadChannel | None = None,
) -> None:
    """One ledger row for a write on the legacy receipt surface: who, through
    which grant, issued by whom, what. The key names the request too, so a
    replay repeats its row and a second write on the same record gets its own.
    ``channel``: how the receipt came in, when not through the web."""

    command = {"action": action, "subjects": subjects}
    if channel is not None:
        command["channel"] = channel
    digest = hashlib.sha256(
        ",".join(subjects).encode() + b"\n" + (request_key or "").encode()
    ).hexdigest()
    connection.execute(
        "insert into public.business_action_receipts"
        " (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
        (
            live.context.actor.space_id,
            live.context.actor.actor_id,
            Jsonb(live.provenance.model_dump(mode="json")),
            f"legacy:{action}:{digest[:40]}",
            digest,
            Jsonb(command),
            Jsonb({"outcome": "applied"}),
        ),
    )


def whatsapp_uploader(connection: Connection, person_id: str, space_id: str) -> Authorization:
    """The linked member a WhatsApp receipt is saved for, held to the rule a
    web upload runs under. The proof locks their grant until the transaction
    ends, so the row written with it names a member who still may upload."""

    live = authorize(
        connection,
        TrustedActor(actor_id=person_id, actor_kind="member", space_id=space_id),
    )
    live.require("prepare")
    return live


def record_whatsapp_upload(
    connection: Connection, live: Authorization, receipt_id: str
) -> None:
    """The ledger row of a receipt WhatsApp brought into a Business, written in
    the transaction that publishes it there. The key names the receipt and
    never a delivery, so the receipt keeps one row."""

    record_legacy_action(
        connection,
        live,
        "receipt_upload",
        [receipt_id],
        request_key="whatsapp",
        channel="whatsapp",
    )
