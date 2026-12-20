"""WhatsApp lists a reaction among the service messages of the 24-hour customer
service window, so it goes only inside that window:
https://developers.facebook.com/docs/whatsapp/cloud-api/guides/send-messages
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

from argus.domain.ingestion.documents.wake import CHANNEL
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
    from argus.domain.ingestion.whatsapp.held import State

Reaction = Literal["👀", "📌", "✅"]
STATES: Mapping[State, Reaction | None] = MappingProxyType(
    {"pending": "👀", "held": "📌", "assigned": "✅", "expired": None}
)
_ORDER: tuple[Reaction | None, ...] = (None, "👀", "📌", "✅")
# Graph codes for a request WhatsApp will refuse again until it changes: an
# unsupported, missing or invalid parameter, or an unsupported message type.
# Every other failure, throttling included, waits for the next pass.
# https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes
REFUSED_CODES = frozenset({"100", "131008", "131009", "131051"})
LEASE = timedelta(seconds=60)
DUE_BATCH = 50
REACTION_DUE = (
    "reaction_envelope is not null"
    " and (reaction_due_at is null or reaction_due_at<=%s)"
    " and (reaction_lease_until is null or reaction_lease_until<=%s)"
)



def saved(settlement: Settlement) -> bool:
    return settlement.status == "captured" and not settlement.duplicate


def next_reaction(shown: Reaction | None, state: State | None) -> Reaction | None:
    wanted = STATES[state] if state is not None else None
    if _ORDER.index(wanted) <= _ORDER.index(shown):
        return None
    return wanted


@dataclass(frozen=True)
class ReactionClaim:
    key: bytes
    sender_hash: bytes
    state: State | None
    duplicate: bool
    shown: Reaction | None
    envelope: bytes
    window_ends_at: datetime
    linked: bool
    lease_until: datetime

    def outlasts(self, at: datetime) -> bool:
        return at < self.lease_until


class PostgresReactions:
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
                f" where {REACTION_DUE}"
                " order by reaction_window_ends_at limit %s",
                (now, now, limit),
            ).fetchall()
        return [bytes(row[0]) for row in rows]

    def claim(self, key: bytes, *, now: datetime) -> ReactionClaim | None:
        lease_until = now + LEASE
        with self.pool.connection() as db:
            row = db.execute(
                "with claimed as (update public.whatsapp_inbound_messages"
                " set reaction_due_at=%s,reaction_lease_until=%s where provider_message_key=%s"
                f" and {REACTION_DUE}"
                " returning provider_message_key,sender_hash,capture_duplicate,reaction,reaction_envelope,"
                "reaction_window_ends_at,sender_link_id,destination_owner_id)"
                " select c.sender_hash,h.state,c.capture_duplicate,c.reaction,c.reaction_envelope,"
                "c.reaction_window_ends_at,exists(select 1 from public.whatsapp_sender_links l"
                " where l.id=c.sender_link_id and l.status='active'"
                " and l.destination_owner_id=c.destination_owner_id) from claimed c"
                " left join public.whatsapp_held_files h on h.provider_message_key=c.provider_message_key",
                (lease_until, lease_until, key, now, now),
            ).fetchone()
        if row is None:
            return None
        sender, state, duplicate, shown, envelope, window_ends_at, linked = row
        return ReactionClaim(
            key, bytes(sender), state, duplicate, shown, bytes(envelope), window_ends_at, linked, lease_until,
        )

    def release(self, claim: ReactionClaim, *, shown: Reaction | None, due_at: datetime) -> None:
        with self.pool.connection() as db, db.pipeline():
            db.execute(
                "select 1 from public.whatsapp_inbound_messages"
                " where provider_message_key=%s and reaction_lease_until=%s for update",
                (claim.key, claim.lease_until),
            )
            db.execute(
                "with released as (update public.whatsapp_inbound_messages m"
                " set reaction=%s,reaction_lease_until=null,reaction_due_at=case"
                " when m.capture_duplicate is distinct from %s or"
                " (select h.state from public.whatsapp_held_files h"
                "  where h.provider_message_key=m.provider_message_key) is distinct from %s"
                " then null else %s end"
                " where m.provider_message_key=%s and m.reaction_lease_until=%s"
                " returning reaction_due_at)"
                " select pg_notify(%s,'') from released where reaction_due_at is null",
                (shown, claim.duplicate, claim.state, due_at, claim.key, claim.lease_until, CHANNEL),
            )

    def finish(self, claim: ReactionClaim, *, shown: Reaction | None) -> None:
        with self.pool.connection() as db:
            db.execute(
                "with released as (update public.whatsapp_inbound_messages set reaction=%s,"
                "reaction_envelope=case when capture_duplicate and not %s then reaction_envelope end,"
                "reaction_window_ends_at=case when capture_duplicate and not %s then reaction_window_ends_at end,"
                "reaction_due_at=null,reaction_lease_until=null"
                " where provider_message_key=%s and reaction_lease_until=%s"
                " returning reaction_envelope)"
                " select pg_notify(%s,'') from released where reaction_envelope is not null",
                (shown, claim.duplicate, claim.duplicate, claim.key, claim.lease_until, CHANNEL),
            )

    def expire(self, *, now: datetime) -> None:
        with self.pool.connection() as db:
            rows = db.execute(
                "update public.whatsapp_inbound_messages m set reaction_envelope=null,"
                "reaction_window_ends_at=null,reaction_due_at=null,reaction_lease_until=null"
                " where m.reaction_envelope is not null and (m.reaction_window_ends_at<=%s"
                " or not exists(select 1 from public.whatsapp_sender_links l"
                " where l.id=m.sender_link_id and l.status='active'))"
                " returning m.sender_hash",
                (now,),
            ).fetchall()
        for row in rows:
            suppressed("reaction_expired", bytes(row[0]))


class FileReactions:
    def __init__(
        self,
        *,
        ledger: PostgresReactions,
        codec: ReplyGroupCodec,
        transport: ReplyTransport,
        clock: Callable[[], datetime],
        enabled: Callable[[], bool],
    ) -> None:
        self.ledger, self.codec, self.transport = ledger, codec, transport
        self.clock, self.enabled = clock, enabled

    async def run_due(self, *, until: float | None = None) -> None:
        if not self.enabled():
            return
        loop = asyncio.get_running_loop()
        due = await asyncio.to_thread(
            self.ledger.due, now=self.clock(), limit=DUE_BATCH
        )
        for key in due:
            if until is not None and loop.time() >= until:
                return
            try:
                await self.react(key)
            except Exception as error:
                logger.warning(
                    "WhatsApp reaction step failed",
                    message_ref=ref(key),
                    failure_mode=type(error).__name__,
                )

    async def react(self, key: bytes) -> None:
        if not self.enabled():
            return
        now = self.clock()
        claim = await asyncio.to_thread(self.ledger.claim, key, now=now)
        if claim is None:
            return
        shown, due_at = await self._step(claim, now)
        if due_at is None:
            await asyncio.to_thread(self.ledger.finish, claim, shown=shown)
        else:
            await asyncio.to_thread(
                self.ledger.release, claim, shown=shown, due_at=due_at
            )

    async def _step(
        self, claim: ReactionClaim, now: datetime
    ) -> tuple[Reaction | None, datetime | None]:
        if not claim.linked:
            suppressed("unknown_sender", claim.sender_hash)
            return claim.shown, None
        if now >= claim.window_ends_at:
            suppressed("reaction_expired", claim.sender_hash)
            return claim.shown, None
        state = claim.state
        due_at = claim.window_ends_at if state in ("pending", "held") else None
        reaction = "" if claim.duplicate else next_reaction(claim.shown, state)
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
        if not claim.outlasts(sending_at + timedelta(seconds=SEND_TIMEOUT)):
            return claim.shown, sending_at
        payload = reaction_payload(
            to=opened["sender"], message_id=opened["message_id"], emoji=reaction
        )
        log = logger.bind(message_ref=ref(claim.key), file_state=state)
        try:
            await asyncio.wait_for(self.transport.send(payload), timeout=SEND_TIMEOUT)
        except Exception as error:
            final = isinstance(error, ReplyFailed) and error.graph_code in REFUSED_CODES
            log.warning(
                "WhatsApp reaction not sent",
                failure_mode=type(error).__name__,
                final=final,
            )
            return claim.shown, None if final else now + DUE_EVERY
        log.info("WhatsApp reaction sent", event="whatsapp_reaction")
        return reaction or None, None if claim.duplicate else due_at
