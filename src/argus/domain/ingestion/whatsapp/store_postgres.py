"""Postgres WhatsApp state. Every statement commits before the caller proceeds."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID

from psycopg import Connection, Cursor, sql
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from argus.domain.business.access import GrantedSpace
from argus.domain.business.people import account_name
from argus.domain.business.transactions import lock_owner
from argus.domain.ingestion.documents.wake import CHANNEL
from argus.domain.ingestion.whatsapp.ai_consent import (
    matches_link_disclosure,
    record_link_consent,
    require_link_disclosure,
)
from argus.domain.ingestion.whatsapp.downloads import (
    DOWNLOAD_DUE,
    MAX_DOWNLOAD_ATTEMPTS,
    OwedDownload,
)
from argus.domain.ingestion.whatsapp.reactions import PostgresReactions, saved
from argus.domain.ingestion.whatsapp.reply_groups import PendingFailure
from argus.domain.ingestion.whatsapp.reply_groups_postgres import PostgresReplyGroups
from argus.domain.ingestion.whatsapp.senders import WORKING_LINK, postgres_senders
from argus.domain.ingestion.whatsapp.store import (
    BUSINESS_CAPTURE,
    UNLINKED_REPLY_RESERVED,
    BusinessCopy,
    CapturePublisher,
    Claim,
    InboundRecord,
    SenderLink,
    Settlement,
    dominican_day,
    revoked,
    settlement_seconds,
    settlement_time,
    unlinked_reply_key,
)
from argus.domain.owner_scope import scope_of

_INBOUND_COLUMNS = (
    "provider_message_key, sender_hash, status, destination_owner_id::text, "
    "connection_id::text, error_code, claim_until, received_at, updated_at, sender_link_id::text,"
    " (download_envelope is not null or (status='failed' and download_attempts>0)), capture_duplicate"
)


def _record(row: tuple) -> InboundRecord:
    key, sender, *rest = row
    return InboundRecord(bytes(key), bytes(sender) if sender is not None else None, *rest)


@contextmanager
def _on_publication_failure() -> Iterator[ExitStack]:
    """Clean uncommitted object writes after releasing the claim transaction."""
    callbacks = ExitStack()
    try:
        yield callbacks
    except BaseException:
        callbacks.close()
        raise


def _limit_statement_time(
    connection: Connection,
    claim_until: datetime,
    now: datetime | Callable[[], datetime],
    deadline: float | None,
) -> datetime | None:
    settled_at = settlement_time(now)
    seconds = settlement_seconds(claim_until, settled_at, deadline)
    if seconds <= 0:
        return None
    milliseconds = max(1, int(seconds * 1000))
    connection.execute(
        "select set_config('statement_timeout', %s, true)", (str(milliseconds),)
    )
    return settled_at


def _active_senders(db: Connection, senders: list[bytes]) -> dict[bytes, SenderLink]:
    return {
        bytes(sender): SenderLink(*row)
        for sender, *row in db.execute(
            "select l.wa_id_hash,l.destination_owner_id::text,l.last4,l.linked_at,l.reply_language,"
            "l.id::text from public.whatsapp_sender_links l"
            f" where l.wa_id_hash=any(%s) and {WORKING_LINK}",
            (senders,),
        )
    }


class PostgresWhatsAppStore:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool
        self.reply_groups = PostgresReplyGroups(pool)
        self.reactions = PostgresReactions(pool)

    def claim(
        self,
        *,
        provider_message_key: bytes,
        sender_hash: bytes,
        now: datetime,
        claim_until: datetime,
    ) -> Claim:
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "insert into public.whatsapp_inbound_messages as m "
                "(provider_message_key, sender_hash, status, claim_until, received_at, "
                "updated_at) values (%s, %s, 'received', %s, %s, %s) "
                "on conflict (provider_message_key) do update "
                "set claim_until = excluded.claim_until, updated_at = excluded.updated_at "
                "where m.status in ('received', 'failed') and m.download_envelope is null "
                "and m.download_attempts=0 and (m.claim_until is null or m.claim_until <= excluded.updated_at) "
                f"returning {_INBOUND_COLUMNS}",
                (
                    provider_message_key,
                    sender_hash,
                    claim_until,
                    now,
                    now,
                ),
            ).fetchone()
            if row is not None:
                return Claim(_record(row), True)
            row = connection.execute(
                f"select {_INBOUND_COLUMNS} from public.whatsapp_inbound_messages "
                "where provider_message_key = %s",
                (provider_message_key,),
            ).fetchone()
        return Claim(_record(row), False)

    @contextmanager
    def accepting(
        self,
        keys: list[bytes],
        senders: list[bytes],
        now: datetime,
    ) -> Iterator[
        tuple[Connection, dict[bytes, InboundRecord], dict[bytes, SenderLink], dict[bytes, UUID]]
    ]:
        with self._pool.connection() as db, db.pipeline():
            plumbing = Cursor(db)
            plumbing.execute("begin")
            messages = db.execute(
                "with arrivals as materialized (select key,sender,"
                " nextval('public.whatsapp_inbound_messages_arrival_sequence_seq') as sequence"
                " from unnest(%s::bytea[],%s::bytea[]) with ordinality as f(key,sender,ordinal)"
                " order by ordinal)"
                " insert into public.whatsapp_inbound_messages as m"
                " (provider_message_key,sender_hash,status,received_at,updated_at,arrival_sequence)"
                " overriding system value select key,sender,'received',%s,%s,sequence from arrivals"
                " order by key on conflict (provider_message_key) do update"
                " set provider_message_key=excluded.provider_message_key"
                f" returning {_INBOUND_COLUMNS}, reply_group_id",
                (keys, senders, now, now),
            )
            links = _active_senders(db, senders)
            claimed = messages.fetchall()
            yield (
                db,
                {bytes(row[0]): _record(row[:-1]) for row in claimed},
                links,
                {bytes(row[0]): row[-1] for row in claimed if row[-1] is not None},
            )
            plumbing.execute("commit")

    def sender_links(self, senders: list[bytes]) -> dict[bytes, SenderLink]:
        with self._pool.connection() as db:
            return _active_senders(db, senders)

    @staticmethod
    def publish_delivery(
        db: Connection, outcomes: list[dict], now: datetime, *, wake: bool
    ) -> None:
        db.execute(
            "with publication as (update public.whatsapp_inbound_messages m"
            " set status=f.status,destination_owner_id=f.owner,error_code=f.code,claim_until=null,"
            " download_envelope=decode(f.envelope,'hex'),download_due_at=case when f.envelope"
            " is not null then %s::timestamptz end,updated_at=%s"
            " from jsonb_to_recordset(%s) f(key text,status text,owner uuid,code text,envelope text)"
            " where m.provider_message_key=decode(f.key,'hex') returning 1)"
            " select case when %s and exists(select from publication) then pg_notify(%s,'') end",
            (now, now, Jsonb(outcomes), wake, CHANNEL),
        )

    def claim_download(self, *, now: datetime, lease: datetime) -> OwedDownload | None:
        with self._pool.connection() as db:
            row = db.execute(
                "with due as (select provider_message_key,download_attempts"
                f" from public.whatsapp_inbound_messages where {DOWNLOAD_DUE}"
                " order by download_due_at,provider_message_key limit 1 for update skip locked)"
                " update public.whatsapp_inbound_messages m set claim_until=%s,updated_at=%s,"
                " download_attempts=case when m.status='rejected' then m.download_attempts "
                " else least(%s,due.download_attempts+1) end from due"
                " where m.provider_message_key=due.provider_message_key"
                " returning m.provider_message_key,m.sender_hash,m.destination_owner_id::text,"
                " m.claim_until,m.download_attempts,due.download_attempts>=%s,m.download_envelope,"
                "m.status='rejected',m.arrival_sequence",
                (now, now, lease, now, MAX_DOWNLOAD_ATTEMPTS, MAX_DOWNLOAD_ATTEMPTS),
            ).fetchone()
        if row is None:
            return None
        return OwedDownload(bytes(row[0]), bytes(row[1]), *row[2:6], bytes(row[6]), row[7], row[8])

    def finish_rejected_download(self, key: bytes, lease: datetime, now: datetime) -> bool:
        with self._pool.connection() as db:
            return db.execute(
                "update public.whatsapp_inbound_messages set claim_until=null,"
                " download_envelope=null,download_due_at=null,updated_at=%s"
                " where provider_message_key=%s and status='rejected'"
                " and claim_until=%s and claim_until>%s and download_envelope is not null",
                (now, key, lease, now),
            ).rowcount == 1

    def retry_download(
        self, key: bytes, lease: datetime, now: datetime, due: datetime
    ) -> None:
        with self._pool.connection() as db:
            db.execute(
                "update public.whatsapp_inbound_messages set status='received',claim_until=null,"
                " download_due_at=%s,updated_at=%s where provider_message_key=%s and claim_until=%s"
                " and claim_until>%s and download_envelope is not null",
                (due, now, key, lease, now),
            )

    def previous_business_copy(
        self, person_id: str, refs: list[str]
    ) -> BusinessCopy | None:
        with self._pool.connection() as db:
            row = db.execute(
                "select c.id::text, c.user_id::text, c.owner_space_id::text "
                "from public.financial_source_connections c "
                "join public.whatsapp_inbound_messages m on m.connection_id=c.id "
                "where c.external_ref=any(%s) and c.source='statement' and c.status<>'disconnected' "
                "and c.owner_space_id is not null and m.status='captured' and m.destination_owner_id=%s "
                "order by m.received_at, m.id limit 1",
                (refs, person_id),
            ).fetchone()
        return BusinessCopy(*row) if row else None

    def settle(
        self,
        *,
        provider_message_key: bytes,
        claim_until: datetime | None,
        settlement: Settlement,
        now: datetime | Callable[[], datetime],
        reply_failure: PendingFailure | None = None,
        publisher: CapturePublisher | None = None,
        deadline: float | None = None,
    ) -> Settlement | None:
        if claim_until is None:
            return None
        seconds = settlement_seconds(claim_until, settlement_time(now), deadline)
        if seconds <= 0:
            return None
        with (
            _on_publication_failure() as rollback,
            self._pool.connection(timeout=seconds) as connection,
            connection.transaction(),
        ):
            if _limit_statement_time(connection, claim_until, now, deadline) is None:
                return None
            owner = settlement.destination_owner_id
            if settlement.status == "captured" and owner is not None:
                # Document purge takes the owner lock before deleting receipts and
                # their inbound rows. Use the same order when publishing a receipt.
                for user in sorted({owner, settlement.storage_user_id or owner}):
                    lock_owner(connection, user)
                if _limit_statement_time(connection, claim_until, now, deadline) is None:
                    return None
            holder = connection.execute(
                "select sender_hash,download_envelope is not null from public.whatsapp_inbound_messages "
                "where provider_message_key = %s and status in ('received', 'failed') "
                "and claim_until = %s for update",
                (provider_message_key, claim_until),
            ).fetchone()
            if holder is None:
                return None
            # Hold the exact link through publication so revoke and capture serialize.
            link_id = None
            if settlement.connection_id is not None:
                if _limit_statement_time(connection, claim_until, now, deadline) is None:
                    return None
                link = self._active(connection, "wa_id_hash", holder[0])
                if link is None or not link.authorizes(settlement):
                    if (
                        publisher is not None
                        and not settlement.duplicate
                        and not connection.execute(
                            "select 1 from public.whatsapp_inbound_messages where connection_id=%s "
                            "and status='captured' limit 1",
                            (settlement.connection_id,),
                        ).fetchone()
                    ):
                        publisher.discard(connection, settlement)
                    settlement = revoked(settlement)
                else:
                    staged = connection.execute(
                        "select owner_space_id from public.financial_source_connections "
                        "where id=%s and user_id=%s for share",
                        (settlement.connection_id, settlement.storage_user_id),
                    ).fetchone()
                    if staged is None or scope_of(staged[0]) != scope_of(
                        settlement.space_id
                    ):
                        raise LookupError("whatsapp_staged_source_missing")
                    link_id = link.id
            # Check expiry after acquiring the locks. The inbound row remains
            # unavailable to another claimant through publication and commit.
            settled_at = _limit_statement_time(connection, claim_until, now, deadline)
            if settled_at is None:
                return None
            if publisher is not None and settlement.status == "captured":
                settlement = publisher.prepare(
                    connection, settlement, provider_message_key, rollback=rollback
                )
            connection.execute(
                "update public.whatsapp_inbound_messages set status = %s, "
                "destination_owner_id = %s, connection_id = %s, error_code = %s, "
                "claim_until = null, updated_at = %s, sender_link_id = %s, capture_duplicate = %s "
                "where provider_message_key = %s",
                (
                    settlement.status,
                    settlement.destination_owner_id,
                    settlement.connection_id,
                    settlement.error_code,
                    settled_at,
                    link_id,
                    settlement.status == "captured" and settlement.duplicate,
                    provider_message_key,
                ),
            )
            if publisher is not None and settlement.route_held_id is not None:
                settlement = publisher.route_saved(connection, settlement)
            if holder[1] and settlement.reading:
                connection.execute("select pg_notify(%s,'')", (CHANNEL,))
            if reply_failure is not None:
                if saved(settlement):
                    self.reactions.enroll_on(
                        connection, provider_message_key, reply_failure
                    )
                self.reply_groups.enqueue_on(connection, reply_failure)
            if settlement_seconds(claim_until, settlement_time(now), deadline) <= 0:
                raise TimeoutError("whatsapp_settlement_timeout")
            return settlement

    @staticmethod
    def mark_repeat_on(db: Connection, owner: str, original: str, target: str) -> None:
        db.execute(
            "update public.whatsapp_inbound_messages m set capture_duplicate=true,"
            " reaction_due_at=case when reaction_lease_until is not null then reaction_due_at end"
            " from public.whatsapp_held_files h where h.provider_message_key=m.provider_message_key"
            " and h.user_id=%s and h.connection_id=%s and h.assigned_connection_id=%s"
            " and m.connection_id=h.assigned_connection_id and h.state='assigned'"
            " and m.status='captured' and not m.capture_duplicate",
            (owner, original, target),
        )

    def renew(
        self,
        *,
        provider_message_key: bytes,
        held: datetime,
        now: datetime,
        claim_until: datetime,
    ) -> datetime | None:
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "update public.whatsapp_inbound_messages "
                "set claim_until = %s, updated_at = %s "
                "where provider_message_key = %s and status in ('received', 'failed') "
                "and claim_until = %s returning claim_until",
                (claim_until, now, provider_message_key, held),
            ).fetchone()
        return None if row is None else row[0]

    def inbound(self, provider_message_key: bytes) -> InboundRecord | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                f"select {_INBOUND_COLUMNS} from public.whatsapp_inbound_messages "
                "where provider_message_key = %s",
                (provider_message_key,),
            ).fetchone()
        return _record(row) if row else None

    def reserve_unlinked_reply(
        self, *, sender_hash: bytes, provider_message_key: bytes, now: datetime
    ) -> bool:
        with self._pool.connection() as connection, connection.transaction():
            (received_at,) = connection.execute(
                "select received_at from public.whatsapp_inbound_messages "
                "where provider_message_key = %s",
                (provider_message_key,),
            ).fetchone()
            key = unlinked_reply_key(sender_hash, dominican_day(received_at))
            row = connection.execute(
                "insert into public.whatsapp_inbound_messages "
                "(provider_message_key, sender_hash, status, error_code, received_at, "
                "updated_at) values (%s, %s, 'rejected', %s, %s, %s) "
                "on conflict (provider_message_key) do nothing returning 1",
                (key, sender_hash, UNLINKED_REPLY_RESERVED, now, now),
            ).fetchone()
        return row is not None

    def captured_connections(self, *, destination_owner_id: str) -> frozenset[str]:
        with self._pool.connection() as connection:
            rows = connection.execute(
                "select distinct wa.connection_id::text from public.whatsapp_inbound_messages wa"
                " join public.financial_source_connections c on c.id=wa.connection_id"
                f" where c.user_id=%s and c.owner_space_id is not null and {BUSINESS_CAPTURE}",
                (destination_owner_id,),
            ).fetchall()
        return frozenset(row[0] for row in rows)

    def issue_code(
        self,
        *,
        destination_owner_id: str,
        code_digest: bytes,
        reply_language: str,
        disclosure: str,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        require_link_disclosure(reply_language, disclosure)
        with self._pool.connection() as connection, connection.transaction():
            lock_owner(connection, destination_owner_id)
            connection.execute(
                "delete from public.whatsapp_link_codes "
                "where destination_owner_id = %s and consumed_at is null",
                (destination_owner_id,),
            )
            connection.execute(
                "insert into public.whatsapp_link_codes "
                "(destination_owner_id, code_digest, reply_language, created_at, "
                "expires_at, disclosure) values (%s, %s, %s, %s, %s, %s)",
                (destination_owner_id, code_digest, reply_language, now, expires_at, disclosure),
            )

    def redeem_code(
        self, *, code_digest: bytes, sender_hash: bytes, last4: str, now: datetime
    ) -> SenderLink | None:
        with self._pool.connection() as db, db.transaction():
            return self.redeem_on(db, code_digest, sender_hash, last4, now)

    @staticmethod
    def redeem_on(
        connection: Connection,
        code_digest: bytes,
        sender_hash: bytes,
        last4: str,
        now: datetime,
    ) -> SenderLink | None:
        row = connection.execute(
            "select destination_owner_id::text, reply_language, disclosure"
            " from public.whatsapp_link_codes"
            " where code_digest=%s and consumed_at is null and expires_at>%s for update",
            (code_digest, now),
        ).fetchone()
        if row is None:
            return None
        owner, reply_language, disclosure = row
        connection.execute(
            "update public.whatsapp_link_codes set consumed_at=%s, disclosure=null where code_digest=%s",
            (now, code_digest),
        )
        if not matches_link_disclosure(reply_language, disclosure):
            return None
        grants = postgres_senders(connection).eligible_businesses(owner)
        if not grants:
            return None
        connection.execute(
            "update public.whatsapp_sender_links "
            "set status = 'revoked', revoked_at = %s "
            "where status = 'active' and (wa_id_hash = %s or destination_owner_id = %s)",
            (now, sender_hash, owner),
        )
        link = connection.execute(
            "insert into public.whatsapp_sender_links "
            "(destination_owner_id, wa_id_hash, last4, reply_language, status, "
            "linked_at) values (%s, %s, %s, %s, 'active', %s) returning id",
            (owner, sender_hash, last4, reply_language, now),
        ).fetchone()
        # Keep one reproducible grant as evidence of authority at redemption.
        # Consent belongs to the link and checks current eligibility at read time.
        record_link_consent(
            connection,
            grant=min(grants, key=lambda grant: grant.grant_id),
            link_id=link[0],
            sender_hash=sender_hash,
            language=reply_language,
            disclosure=disclosure,
        )
        return SenderLink(owner, last4, now, reply_language, str(link[0]))

    def eligible_businesses(self, person_id: str) -> tuple[GrantedSpace, ...]:
        with self._pool.connection() as db:
            return postgres_senders(db).eligible_businesses(person_id)

    def account_name(self, person_id: str) -> str | None:
        with self._pool.connection() as db:
            return account_name(db, person_id)

    @staticmethod
    def _active(connection: Connection, column: str, value: object) -> SenderLink | None:
        row = connection.execute(
            sql.SQL(
                "select l.destination_owner_id::text, l.last4, l.linked_at, l.reply_language, "
                "l.id::text from public.whatsapp_sender_links l "
                f"where {{}} = %s and {WORKING_LINK} for share"
            ).format(sql.Identifier("l", column)),
            (value,),
        ).fetchone()
        return SenderLink(*row) if row else None

    def sender_link(self, *, sender_hash: bytes) -> SenderLink | None:
        with self._pool.connection() as db:
            return self._active(db, "wa_id_hash", sender_hash)

    def destination_link(self, *, destination_owner_id: str) -> SenderLink | None:
        with self._pool.connection() as db:
            return self._active(db, "destination_owner_id", destination_owner_id)

    def active_capture_link(self, owner_id: str) -> str | None:
        with self._pool.connection() as db:
            link = self._active(db, "destination_owner_id", owner_id)
            return link.id if link else None

    def held_read_refusal(
        self, *, owner_id: str, sender_link_id: str
    ) -> Literal["no_eligible_business", "read_failed"] | None:
        with self._pool.connection() as db:
            linked = db.execute(
                "select 1 from public.whatsapp_sender_links where id=%s"
                " and destination_owner_id=%s and status='active' for share",
                (sender_link_id, owner_id),
            ).fetchone()
            if linked is None:
                return "read_failed"
            if not postgres_senders(db).eligible_businesses(owner_id):
                return "no_eligible_business"
            return None

    def revoke(self, *, destination_owner_id: str, now: datetime) -> bool:
        with self._pool.connection() as connection, connection.transaction():
            connection.execute(
                "delete from public.whatsapp_link_codes "
                "where destination_owner_id = %s and consumed_at is null",
                (destination_owner_id,),
            )
            cursor = connection.execute(
                "update public.whatsapp_sender_links "
                "set status = 'revoked', revoked_at = %s "
                "where destination_owner_id = %s and status = 'active'",
                (now, destination_owner_id),
            )
            return cursor.rowcount > 0
