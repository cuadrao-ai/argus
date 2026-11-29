"""The reaction on a sender's own message follows the file, not the read (#2562).

👀 says the file is saved and we are working on it. ✅ replaces it once we are
done and the file is in Cuadrao, read or not: «No se pudo leer» is fixed in the
app. A file we did not save gets none, because its reply already says why. The
state comes from what the app shows: a Business file is done when its Bandeja
row leaves Leyendo, a file in Archivos sin negocio when its read has settled.
A reaction only moves forward, none to 👀 to ✅, and one sender holds a file at
a time and sends only while its claim outlasts the send, so a retry never shows
an older reaction over a newer one.

WhatsApp lists a reaction among the service messages of the 24-hour customer
service window, so it goes only inside that window and only while outbound is
on: https://developers.facebook.com/docs/whatsapp/cloud-api/guides/send-messages
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from loguru import logger
from psycopg import Connection
from psycopg_pool import ConnectionPool

from argus.domain.ingestion.secrets import SecretUnreadable
from argus.domain.ingestion.whatsapp.identity import ref
from argus.domain.ingestion.whatsapp.replies import (
    ReplyFailed,
    ReplyTransport,
    reaction_payload,
)
from argus.domain.ingestion.whatsapp.reply_groups import (
    DUE_EVERY,
    SEND_TIMEOUT,
    WINDOW,
    PendingFailure,
    ReplyGroupCodec,
    suppressed,
)
from argus.domain.ingestion.whatsapp.store import Settlement

if TYPE_CHECKING:
    from argus.domain.ingestion.documents.service import DocumentsService

FileState = Literal["working", "read_limit", "done", "not_saved"]
Reaction = Literal["👀", "✅"]


@dataclass(frozen=True)
class Shown:
    reaction: Reaction | None
    #: When to look at the file again; None once its reaction is final.
    recheck: timedelta | None


STATES: Mapping[FileState, Shown] = MappingProxyType(
    {
        "working": Shown("👀", DUE_EVERY),
        # A read the limit holds is started again at most every ten minutes.
        "read_limit": Shown("👀", timedelta(minutes=10)),
        "done": Shown("✅", None),
        "not_saved": Shown(None, None),
    }
)
_ORDER: tuple[Reaction | None, ...] = (None, "👀", "✅")
LEASE = timedelta(seconds=60)
DUE_BATCH = 50


def saved(settlement: Settlement) -> bool:
    """We saved a new file: it gets blue check marks and a reaction."""

    return settlement.status == "captured" and not settlement.duplicate


def next_reaction(shown: Reaction | None, state: FileState) -> Reaction | None:
    """The reaction to send now, or None when the message already shows it."""

    wanted = STATES[state].reaction
    if _ORDER.index(wanted) <= _ORDER.index(shown):
        return None
    return wanted


def file_state(documents: DocumentsService, connection_id: str) -> FileState:
    """The state of a saved file, read the way the app reads it."""

    from argus.domain.business.bandeja_group import READ_HELD, in_leyendo
    from argus.domain.business.read_budget import READ_BUDGET_REFUSALS
    from argus.domain.business.receipts import compose
    from argus.domain.ingestion.connections import ConnectionNotFound
    from argus.domain.ingestion.documents.service import DocumentServiceError
    from argus.domain.owner_scope import space_id

    user = documents.store.owner(connection_id=connection_id)
    if user is None:
        return "done"
    try:
        row = documents.hub.connections.get_any_scope(
            user_id=user, connection_id=connection_id
        )
        if space_id(row.scope) is None:
            # The held-file list says "reading" from this same call.
            draft = documents.store.draft(user_id=user, connection_id=connection_id)
            if draft is None:
                return "done"
            if draft.read_pending(
                business_permission=None,
                lease_until=row.lease_until,
                now=documents.hub.clock(),
            ):
                return "working"
            return "read_limit" if draft.error_code in READ_BUDGET_REFUSALS else "done"
        draft, pending = documents.get_with_read_pending(
            user_id=user, connection_id=connection_id, scope=row.scope
        )
    except (ConnectionNotFound, DocumentServiceError):
        return "done"
    attention = compose(
        draft,
        documents.store.get(user_id=user, connection_id=connection_id),
        (),
        read_pending=pending,
    ).attention
    if not in_leyendo(read_pending=pending, attention=attention):
        return "done"
    return "read_limit" if attention in READ_HELD else "working"


@dataclass(frozen=True)
class ReactionClaim:
    key: bytes
    sender_hash: bytes
    connection_id: str
    shown: Reaction | None
    envelope: bytes
    window_ends_at: datetime
    linked: bool
    #: The ``reaction_due_at`` this claim wrote; only its holder may release it.
    token: datetime


class PostgresReactions:
    """Each saved file's reaction lives on its inbound row while it can change.

    The capture transaction keeps the sealed reply sample and the window end.
    Both are erased once ✅ is shown, the window ends or the sender link ends.
    ``reaction`` is what WhatsApp accepted. ``reaction_due_at`` is both the
    claim and the next time to look."""

    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    @staticmethod
    def enroll_on(db: Connection, key: bytes, pending: PendingFailure) -> None:
        db.execute(
            "update public.whatsapp_inbound_messages set reaction_envelope=%s,"
            "reaction_window_ends_at=%s where provider_message_key=%s"
            " and status='captured' and not capture_duplicate"
            " and reaction is null and reaction_envelope is null",
            (base64.b64decode(pending.sample["sealed"]), pending.sent_at + WINDOW, key),
        )

    def due(self, *, now: datetime, limit: int) -> list[bytes]:
        with self.pool.connection() as db:
            rows = db.execute(
                "select provider_message_key from public.whatsapp_inbound_messages"
                " where reaction_envelope is not null"
                " and (reaction_due_at is null or reaction_due_at<=%s)"
                " order by reaction_window_ends_at limit %s",
                (now, limit),
            ).fetchall()
        return [bytes(row[0]) for row in rows]

    def claim(self, key: bytes, *, now: datetime) -> ReactionClaim | None:
        token = now + LEASE
        with self.pool.connection() as db:
            row = db.execute(
                "with claimed as (update public.whatsapp_inbound_messages m"
                " set reaction_due_at=%s where m.provider_message_key=%s"
                " and m.reaction_envelope is not null"
                " and (m.reaction_due_at is null or m.reaction_due_at<=%s)"
                " returning m.sender_hash,m.connection_id,m.reaction,m.reaction_envelope,"
                "m.reaction_window_ends_at,m.sender_link_id,m.destination_owner_id)"
                " select c.sender_hash,c.connection_id::text,c.reaction,c.reaction_envelope,"
                "c.reaction_window_ends_at,exists(select 1 from public.whatsapp_sender_links l"
                " where l.id=c.sender_link_id and l.status='active'"
                " and l.destination_owner_id=c.destination_owner_id) from claimed c",
                (token, key, now),
            ).fetchone()
        if row is None:
            return None
        sender, connection, shown, envelope, window_ends_at, linked = row
        return ReactionClaim(
            key, bytes(sender), connection, shown, bytes(envelope), window_ends_at, linked, token
        )

    def release(
        self, claim: ReactionClaim, *, shown: Reaction | None, due_at: datetime | None
    ) -> None:
        """Record what the message shows; a None ``due_at`` stops watching it."""

        with self.pool.connection() as db:
            if due_at is None:
                db.execute(
                    "update public.whatsapp_inbound_messages set reaction=%s,"
                    "reaction_envelope=null,reaction_window_ends_at=null,reaction_due_at=null"
                    " where provider_message_key=%s and reaction_due_at=%s",
                    (shown, claim.key, claim.token),
                )
            else:
                db.execute(
                    "update public.whatsapp_inbound_messages set reaction=%s,reaction_due_at=%s"
                    " where provider_message_key=%s and reaction_due_at=%s",
                    (shown, due_at, claim.key, claim.token),
                )

    def expire(self, *, now: datetime) -> None:
        """Erase every envelope whose window ended or whose sender link ended."""

        with self.pool.connection() as db:
            rows = db.execute(
                "update public.whatsapp_inbound_messages m set reaction_envelope=null,"
                "reaction_window_ends_at=null,reaction_due_at=null"
                " where m.reaction_envelope is not null and (m.reaction_window_ends_at<=%s"
                " or not exists(select 1 from public.whatsapp_sender_links l"
                " where l.id=m.sender_link_id and l.status='active'))"
                " returning m.sender_hash",
                (now,),
            ).fetchall()
        for row in rows:
            suppressed("reaction_expired", bytes(row[0]))


@dataclass(frozen=True)
class SavedFiles:
    """Where saved files' reactions are kept, and how a file's state is read."""

    ledger: PostgresReactions
    state_of: Callable[[str], FileState]


class FileReactions:
    def __init__(
        self,
        *,
        files: SavedFiles,
        codec: ReplyGroupCodec,
        transport: ReplyTransport,
        clock: Callable[[], datetime],
        enabled: Callable[[], bool],
    ) -> None:
        self.files, self.codec, self.transport = files, codec, transport
        self.clock, self.enabled = clock, enabled

    async def run_due(self, *, until: float | None = None) -> None:
        """React on every file due now; one file's failure never stops the rest."""

        loop = asyncio.get_running_loop()
        due = await asyncio.to_thread(
            self.files.ledger.due, now=self.clock(), limit=DUE_BATCH
        )
        for key in due:
            if until is not None and loop.time() >= until:
                return
            try:
                await self.react(key)
            except Exception as error:  # noqa: BLE001
                logger.warning(
                    "WhatsApp reaction step failed",
                    message_ref=ref(key),
                    failure_mode=type(error).__name__,
                )

    async def react(self, key: bytes) -> None:
        now = self.clock()
        claim = await asyncio.to_thread(self.files.ledger.claim, key, now=now)
        if claim is None:
            return
        shown, due_at = await self._step(claim, now)
        await asyncio.to_thread(
            self.files.ledger.release, claim, shown=shown, due_at=due_at
        )

    async def _step(
        self, claim: ReactionClaim, now: datetime
    ) -> tuple[Reaction | None, datetime | None]:
        """What the message shows after this step, and when to look again."""

        if not claim.linked:
            suppressed("unknown_sender", claim.sender_hash)
            return claim.shown, None
        if now >= claim.window_ends_at:
            suppressed("reaction_expired", claim.sender_hash)
            return claim.shown, None
        state = await asyncio.to_thread(self.files.state_of, claim.connection_id)
        recheck = STATES[state].recheck
        due_at = None if recheck is None else now + recheck
        reaction = next_reaction(claim.shown, state)
        if reaction is None:
            return claim.shown, due_at
        if not self.enabled():
            return claim.shown, now + DUE_EVERY
        try:
            opened = self.codec.opened(claim.key.hex(), claim.envelope, claim.sender_hash)
        except SecretUnreadable:
            suppressed("unreadable", claim.sender_hash)
            return claim.shown, None
        sending_at = self.clock()
        if sending_at >= claim.window_ends_at:
            suppressed("reaction_expired", claim.sender_hash)
            return claim.shown, None
        # Another sender may claim this file once the claim lapses; the send
        # must end first, or an older reaction could land after a newer one.
        if sending_at + timedelta(seconds=SEND_TIMEOUT) >= claim.token:
            return claim.shown, sending_at
        log = logger.bind(message_ref=ref(claim.key), file_state=state)
        try:
            await asyncio.wait_for(
                self.transport.send(
                    reaction_payload(
                        to=opened["sender"], message_id=opened["message_id"], emoji=reaction
                    )
                ),
                timeout=SEND_TIMEOUT,
            )
        except Exception as error:  # noqa: BLE001
            # WhatsApp refuses a reaction on a message it cannot react to with a 400.
            final = isinstance(error, ReplyFailed) and str(error).startswith("400")
            log.warning(
                "WhatsApp reaction not sent",
                failure_mode=type(error).__name__,
                final=final,
            )
            return claim.shown, None if final else now + DUE_EVERY
        log.info("WhatsApp reaction sent", event="whatsapp_reaction")
        return reaction, due_at
