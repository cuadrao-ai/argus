"""Private Personal drafts waiting for assignment; W9 owns the webhook caller.

The held row owns state and reason. The draft marker is immutable provenance.
Assignment and expiry share owner, source and row locks. Adoption and transfer
must use BoundPool inside assignment before settling the held row once.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from loguru import logger
from psycopg import Cursor
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from argus.domain.account_facts import account_open_sql
from argus.domain.business.read_budget import (
    InMemoryHeldReadBudget,
    InMemoryReadBudget,
    PostgresHeldReadBudget,
)
from argus.domain.business.transactions import lock_owner
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.store import DocumentStore, InMemoryDocumentStore
from argus.domain.ingestion.documents.store_postgres import (
    STAGED,
    PostgresDocumentStore,
    lock_sources,
)
from argus.domain.ingestion.documents.wake import CHANNEL
from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings
from argus.domain.ingestion.whatsapp.downloads import DOWNLOAD_DUE
from argus.domain.ingestion.whatsapp.reactions import REACTION_DUE
from argus.domain.ingestion.whatsapp.routing import Reason as Reason
from argus.domain.owner_scope import space_id

MARK = "whatsapp_held"
#: How long a held file waits for a Business before it is erased.
HELD_FILE_WAIT = timedelta(days=30)
State = Literal["pending", "held", "assigned", "expired"]
StoredReason = Reason | Literal["matched"]


@dataclass(frozen=True)
class HeldFile:
    id: str
    user_id: str
    sender_link_id: str
    provider_message_key: bytes
    connection_id: str
    reason: StoredReason | None
    held_at: datetime | None
    state: State = "held"
    assigned_space_id: str | None = None
    assigned_connection_id: str | None = None
    settled_at: datetime | None = None


@dataclass(frozen=True)
class HeldSource:
    """A held file's Personal copy, as its rows say."""

    lease_until: datetime | None
    draft: DocumentDraft
    source_path: str | None
    rebuilt_path: str | None
    rebuilt_media_type: str | None
    rebuilt_size_bytes: int | None
    rebuilt_sha256: str | None


_HELD = tuple(field.name for field in fields(HeldFile))
#: Every read names its columns, so a column added later is never fetched.
_COLUMNS = ",".join(_HELD)
_H = ",".join(f"h.{name}" for name in _HELD)
_SOURCE = (
    "c.lease_until,d.draft,d.source_path,d.rebuilt_path,"
    "d.rebuilt_media_type,d.rebuilt_size_bytes,d.rebuilt_sha256"
)
_PERSONAL = (
    " left join public.financial_source_connections c on c.id=h.connection_id"
    " and c.user_id=h.user_id and c.owner_space_id is null and c.status<>'disconnected'"
    " left join public.financial_document_extractions d on d.connection_id=c.id"
    " and d.user_id=c.user_id and d.draft is not null"
)
#: Whether assigned row ``h`` still owes its landing: the Business file it was
#: handed is live and as the assignment staged it. Nothing else records it.
OWED = (
    "exists(select 1 from public.financial_document_extractions t"
    " join public.financial_source_connections b on b.id=t.connection_id"
    " and b.status<>'disconnected'"
    f" where t.connection_id=h.assigned_connection_id and {STAGED})"
)
#: One landing a sender is owed for one Business file: the held file, its
#: Personal copy, and the staged Business file's owner and object paths.
_OWED_LANDING = (
    f"select {_H},{_SOURCE},(select b.user_id::text from"
    " public.financial_source_connections b"
    " where b.id=h.assigned_connection_id) as business_owner,"
    "s.source_path as sealed_path,s.rebuilt_path as rebuilt_copy_path"
    f" from public.whatsapp_held_files h{_PERSONAL}"
    " join public.financial_document_extractions s"
    " on s.connection_id=h.assigned_connection_id"
    " where h.user_id=%s and h.assigned_connection_id=%s"
    f" and h.state='assigned' and {OWED}"
    " order by h.settled_at,h.id limit 1"
)


def _source(row: dict[str, Any]) -> HeldSource | None:
    if row["draft"] is None:
        return None
    return HeldSource(
        **{
            field.name: row[field.name]
            for field in fields(HeldSource)
            if field.name != "draft"
        },
        draft=DocumentDraft.model_validate(row["draft"]),
    )


@dataclass(frozen=True)
class OwedLanding:
    """One landing as its rows say: the held file, its Personal copy, and the
    Business file the assignment staged, with its owner and the object paths
    that row names."""

    file: HeldFile
    source: HeldSource | None
    owner: str
    sealed_path: str
    rebuilt_path: str | None

    def same_objects(self, later: OwedLanding) -> bool:
        """Whether the rows name the same objects for ``later``, so what
        storage answered for this landing is true for that one too."""
        return self._objects == later._objects

    @property
    def _objects(self) -> tuple[object, ...]:
        held = self.source
        return (
            self.owner,
            self.sealed_path,
            self.rebuilt_path,
            held and (held.source_path, held.rebuilt_path),
        )


def _owed(row: dict[str, Any] | None) -> OwedLanding | None:
    if row is None:
        return None
    return OwedLanding(
        _row(row),
        _source(row),
        row["business_owner"],
        row["sealed_path"],
        row["rebuilt_copy_path"],
    )


@dataclass(frozen=True)
class WaitingFile:
    held: HeldFile
    draft: DocumentDraft


def is_held(draft: DocumentDraft) -> bool:
    return draft.resolution.get(MARK) is True


def held_read_pending(
    draft: DocumentDraft, *, lease_until: datetime | None, now: datetime
) -> bool:
    """A held file has no Business, so only its own consent can hold a read."""

    return draft.read_pending(business_permission=None, lease_until=lease_until, now=now)


class BoundPool:
    """Share an existing transaction and its locks with the document store."""

    def __init__(self, connection: Any) -> None:
        self.db = connection

    def connection(self) -> Any:
        return nullcontext(self.db)


def _row(row: dict[str, Any]) -> HeldFile:
    return HeldFile(
        **{
            name: str(row[name])
            if row[name] is not None and (name.endswith("_id") or name == "id")
            else row[name]
            for name in _HELD
        }
    )


@contextmanager
def _lent(pool: Any) -> Iterator[Any]:
    """A pooled connection whose caller begins and ends the transaction in
    statements of its own, so they travel with its other statements instead
    of costing a round trip each. What the caller leaves open is rolled back."""
    with pool.connection() as db:
        before, db.autocommit = db.autocommit, True
        try:
            yield db
        finally:
            if not db.closed:
                try:
                    db.rollback()
                    db.autocommit = before
                except BaseException:
                    # The pool drops a closed connection, so none goes back changed.
                    db.close()
                    raise


class PostgresHeldFiles:
    def __init__(self, store: PostgresDocumentStore) -> None:
        self.store, self.pool = store, store._pool

    def capture(
        self,
        *,
        user_id: str,
        sender_link_id: str,
        provider_message_key: bytes,
        reason: Reason | None,
        now: datetime,
    ) -> Callable[[Any, str], None]:
        """An upload hook commits row and mark before dispatch sees the draft."""

        def captured(db: Any, connection_id: str) -> None:
            self._hold(
                db,
                user_id,
                sender_link_id,
                provider_message_key,
                connection_id,
                reason,
                now,
            )

        return captured

    def _hold(
        self,
        db: Any,
        user_id: str,
        sender_link_id: str,
        provider_message_key: bytes,
        connection_id: str,
        reason: Reason | None,
        now: datetime,
    ) -> HeldFile:
        found = db.execute(
            "select c.owner_space_id,c.lease_until,d.draft,d.batch from public.financial_source_connections c"
            " join public.financial_document_extractions d on d.connection_id=c.id and d.user_id=c.user_id"
            " where c.id=%s and c.user_id=%s for update of c,d",
            (connection_id, user_id),
        ).fetchone()
        if found is None or found[0] is not None:
            raise ValueError("held_file_requires_personal_draft")
        if not found[2].get("resolution", {}).get(MARK) and (
            found[3] is not None or found[1] is not None and found[1] > now
        ):
            raise ValueError("held_file_already_read")
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "insert into public.whatsapp_held_files(user_id,sender_link_id,provider_message_key,connection_id,state,reason,held_at) values(%s,%s,%s,%s,%s,%s,%s) on conflict(provider_message_key) do nothing returning " + _COLUMNS,
                (
                    user_id,
                    sender_link_id,
                    provider_message_key,
                    connection_id,
                    "pending" if reason is None else "held",
                    reason,
                    now if reason is not None else None,
                ),
            )
            saved = cursor.fetchone()
            if saved is None:
                cursor.execute(
                    f"select {_COLUMNS} from public.whatsapp_held_files"
                    " where provider_message_key=%s",
                    (provider_message_key,),
                )
                saved = cursor.fetchone()
            row = _row(saved)
        if row.user_id != user_id or row.connection_id != connection_id:
            raise ValueError("held_message_conflict")
        db.execute(
            "update public.financial_document_extractions set draft=jsonb_set(draft,'{resolution}',coalesce(draft->'resolution','{}'::jsonb)||%s) where user_id=%s and connection_id=%s",
            (Jsonb({MARK: True}), user_id, connection_id),
        )
        return row

    def hold(
        self,
        *,
        user_id: str,
        sender_link_id: str,
        provider_message_key: bytes,
        connection_id: str,
        reason: Reason | None,
        now: datetime,
    ) -> HeldFile:
        with self.pool.connection() as db, db.transaction():
            lock_owner(db, user_id)
            lock_sources(db, user_id)
            return self._hold(
                db,
                user_id,
                sender_link_id,
                provider_message_key,
                connection_id,
                reason,
                now,
            )

    def waiting_run(self, user_id: str) -> tuple[str, datetime, datetime, int] | None:
        with self.pool.connection() as db:
            return db.execute(
                """
                with waiting as (
                    select h.id, h.held_at, h.state,
                           coalesce(h.held_at > max(h.settled_at) over (
                               order by h.held_at, h.id
                               rows between unbounded preceding and 1 preceding), true) as starts
                    from public.whatsapp_held_files h
                    where h.user_id = %(user)s and h.held_at is not null
                      and exists (
                          select 1 from public.whatsapp_held_files e
                          where e.user_id = %(user)s and e.state = 'held')
                ), runs as (
                    select w.*, max(held_at) filter (where starts) over (
                        order by held_at, id rows unbounded preceding) as started_at
                    from waiting w
                )
                select id::text, held_at,
                       min(started_at) over (), count(*) over ()
                from runs where state = 'held'
                order by held_at desc, id desc limit 1
                """,
                {"user": user_id},
            ).fetchone()

    def waiting_count(self, user_id: str) -> int:
        with self.pool.connection() as db:
            return db.execute(
                "select count(*) from public.whatsapp_held_files where user_id=%s and state='held'",
                (user_id,),
            ).fetchone()[0]

    def requeue(
        self, db: Any, user_id: str, connection_id: str, *, reason: Reason = "held_read_cap"
    ) -> bool:
        changed = db.execute(
            "update public.whatsapp_held_files set state='pending',reason=null,held_at=null"
            " where user_id=%s and connection_id=%s and state='held' and reason=%s",
            (user_id, connection_id, reason),
        )
        return changed.rowcount > 0

    def recheck_inputs(self, db: Any, user: str) -> list[tuple[HeldFile, HeldSource, Any]]:
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"select {_H},{_SOURCE},d.batch from public.whatsapp_held_files h{_PERSONAL}"
                " where h.user_id=%s and h.state='held' and d.draft is not null"
                " order by h.held_at,h.id for update of h",
                (user,),
            )
            return [(_row(row), source, row["batch"]) for row in cursor if (source := _source(row))]

    def recheck_versions(
        self, *, check_downloads_at: datetime | None = None
    ) -> dict[str, str]:
        due = (
            f" union all select '', '' where exists(select from public.whatsapp_inbound_messages where {DOWNLOAD_DUE})"
            if check_downloads_at is not None
            else ""
        )
        args = (
            (check_downloads_at, check_downloads_at)
            if check_downloads_at is not None
            else ()
        )
        with self.pool.connection() as db:
            return dict(
                db.execute(
                    "with waiting as (select h.user_id,string_agg(row(h.id,h.xmin,c.version)::text,','"
                    " order by h.id) as files from public.whatsapp_held_files h"
                    " join public.financial_source_connections c on c.id=h.connection_id"
                    " where h.state='held' group by h.user_id)"
                    " select w.user_id::text,md5(w.files || coalesce((select string_agg("
                    " row(l.id,l.xmin)::text,',' order by l.id) from public.whatsapp_sender_links l"
                    " where l.destination_owner_id=w.user_id),'') || coalesce((select string_agg("
                    " row(g.id,g.xmin,s.xmin,g.expires_at <= now(),"
                    " array(select row(a.id,a.xmin,a.expires_at <= now())::text"
                    " from public.business_client_grants a where a.space_id=s.id order by a.id),"
                    " array(select row(c.id,c.xmin)::text from public.business_receipt_reading_consents c"
                    " where c.space_id=s.id order by c.id))::text,',' order by g.id)"
                    " from public.business_client_grants g join public.spaces s on s.id=g.space_id"
                    " where g.grantee_id=w.user_id),'')"
                    f" || ({account_open_sql('w.user_id')})::text) from waiting w" + due,
                    args,
                ).fetchall()
            )

    def set_reason(self, db: Any, user_id: str, connection_id: str, reason: Reason, now: datetime) -> None:
        db.execute(
            "update public.whatsapp_held_files set state='held',reason=%s,held_at=coalesce(held_at,%s)"
            " where user_id=%s and connection_id=%s and state in ('pending','held')",
            (reason, now, user_id, connection_id),
        )

    def source_for(self, db: Any, row: HeldFile) -> HeldSource | None:
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"select {_H},{_SOURCE} from public.whatsapp_held_files h{_PERSONAL}"
                " where h.id=%s and h.user_id=%s",
                (row.id, row.user_id),
            )
            found = cursor.fetchone()
        return _source(found) if found else None

    def open_id(self, db: Any, user_id: str, connection_id: str) -> tuple[str, str] | None:
        return db.execute(
            "select sender_link_id::text,id::text from public.whatsapp_held_files where user_id=%s"
            " and connection_id=%s and state in ('pending','held') order by held_at,id limit 1",
            (user_id, connection_id),
        ).fetchone()

    def open_siblings(self, db: Any, user_id: str, connection_id: str) -> list[tuple]:
        return db.execute(
            "select id::text,provider_message_key,sender_link_id from public.whatsapp_held_files"
            " where user_id=%s and connection_id=%s and state in ('pending','held') for update",
            (user_id, connection_id),
        ).fetchall()

    def list_for_user(self, user_id: str) -> list[HeldFile]:
        with self.pool.connection() as db, db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"select {_COLUMNS} from public.whatsapp_held_files"
                " where user_id=%s order by held_at,id",
                (user_id,),
            )
            return [_row(row) for row in cursor.fetchall()]

    def waiting_for_user(
        self, user_id: str, held_id: str | None = None
    ) -> list[WaitingFile]:
        with self.pool.connection() as db, db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"select {_H},d.draft from public.whatsapp_held_files h"
                " join public.financial_document_extractions d on (d.user_id,d.connection_id)=(h.user_id,h.connection_id)"
                " where h.user_id=%s and h.state='held'"
                " and (%s::uuid is null or h.id=%s) order by h.held_at desc,h.id",
                (user_id, held_id, held_id),
            )
            pending = []
            for row in cursor.fetchall():
                draft = DocumentDraft.model_validate(row.pop("draft"))
                pending.append(WaitingFile(_row(row), draft))
            return pending

    @contextmanager
    def assignment(
        self, user_id: str, held_id: str
    ) -> Iterator[tuple[Any, HeldFile | None]]:
        """W9 adopts and settles in this transaction; expiry takes the same locks."""
        with self.pool.connection() as db, db.transaction():
            lock_owner(db, user_id)
            lock_sources(db, user_id)
            with db.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"select {_COLUMNS} from public.whatsapp_held_files"
                    " where id=%s and user_id=%s for update",
                    (held_id, user_id),
                )
                found = cursor.fetchone()
            yield db, _row(found) if found else None

    @contextmanager
    def assigning(
        self, user_id: str, held_id: str
    ) -> Iterator[tuple[Any, Callable[[], tuple[HeldFile | None, HeldSource | None]]]]:
        """``assignment`` for a caller that answers at once. The transaction's
        start, its locks and the read of the file with its Personal copy wait
        for the first answer the caller reads, and every statement the caller
        adds travels the same way: only a statement whose answer is read
        costs a round trip. The caller reads the file through the function
        it is handed, and marks no savepoint."""
        with _lent(self.pool) as db, db.pipeline():
            # A plain cursor: these statements are not the request's own.
            plumbing = Cursor(db)
            plumbing.execute("begin")
            lock_owner(db, user_id)
            lock_sources(db, user_id)
            cursor = db.cursor(row_factory=dict_row)
            cursor.execute(
                f"select {_H},{_SOURCE} from public.whatsapp_held_files h{_PERSONAL}"
                " where h.id=%s and h.user_id=%s for update of h",
                (held_id, user_id),
            )

            def found() -> tuple[HeldFile | None, HeldSource | None]:
                row = cursor.fetchone()
                return (_row(row), _source(row)) if row else (None, None)

            yield db, found
            plumbing.execute("commit")

    def assign_messages(
        self, db: Any, row: HeldFile, business_id: str, connection_id: str, now: datetime
    ) -> bool:
        """Every open message of the file leaves the held list for the Business,
        with its landing owed, and the documents worker is told at commit."""
        moved = db.execute(
            "with held as (update public.whatsapp_held_files set state='assigned',"
            "reason=coalesce(reason,'matched'),assigned_space_id=%s,assigned_connection_id=%s,"
            "settled_at=%s where user_id=%s and connection_id=%s and state in ('pending','held')"
            " returning provider_message_key,sender_link_id),"
            " messages as (update public.whatsapp_inbound_messages m set connection_id=%s"
            " from held where m.provider_message_key=held.provider_message_key"
            " and m.sender_link_id=held.sender_link_id and m.destination_owner_id=%s"
            " and m.connection_id=%s and m.status='captured' returning 1)"
            " select (select count(*) from held),(select count(*) from messages),"
            "pg_notify(%s,'')",
            (
                business_id, connection_id, now, row.user_id, row.connection_id,
                connection_id, row.user_id, row.connection_id, CHANNEL,
            ),
        ).fetchone()
        return moved[0] > 0 and moved[0] == moved[1]

    def unlanded(
        self,
        limit: int,
        after: tuple[datetime, str] | None = None,
        *,
        check_downloads_at: datetime | None = None,
        check_reactions_at: datetime | None = None,
    ) -> list[tuple[str, str, datetime]]:
        """Assigned files the worker still owes a landing, oldest first, past
        ``after``: sender, Business file, when it was assigned. Read from the
        staged files, which the index of documents in flight holds."""
        since, connection_id = after or (None, None)
        due = (
            f" union all select '', '', null where exists(select from public.whatsapp_inbound_messages where {DOWNLOAD_DUE})"
            if check_downloads_at is not None
            else ""
        )
        args = (
            (check_downloads_at, check_downloads_at)
            if check_downloads_at is not None
            else ()
        )
        if check_reactions_at is not None:
            due += (
                f" union all select '', 'reaction', null"
                f" where exists(select from public.whatsapp_inbound_messages where {REACTION_DUE})"
            )
            args += (check_reactions_at, check_reactions_at)
        with self.pool.connection() as db:
            return db.execute(
                "(select h.user_id::text,h.assigned_connection_id::text,min(h.settled_at)"
                " from public.financial_document_extractions t"
                " join public.whatsapp_inbound_messages m on m.connection_id=t.connection_id"
                " join public.whatsapp_held_files h"
                " on h.provider_message_key=m.provider_message_key"
                " and h.assigned_connection_id=t.connection_id and h.state='assigned'"
                f" where {STAGED} and {OWED}"
                " group by 1,2 having %s::timestamptz is null"
                " or (min(h.settled_at),h.assigned_connection_id::text)>(%s,%s)"
                " order by 3,2 limit %s)" + due,
                (since, since, connection_id, limit, *args),
            ).fetchall()

    def owing(self, connection_id: str) -> str | None:
        """The sender whose assigned file this Business file still waits for."""
        with self.pool.connection() as db:
            found = db.execute(
                "select h.user_id::text from public.whatsapp_inbound_messages m"
                " join public.whatsapp_held_files h"
                " on h.provider_message_key=m.provider_message_key"
                " and h.assigned_connection_id=m.connection_id and h.state='assigned'"
                f" where m.connection_id=%s and {OWED} limit 1",
                (connection_id,),
            ).fetchone()
        return found[0] if found else None

    def owed(self, user_id: str, connection_id: str) -> OwedLanding | None:
        """One owed landing, read with no lock. None when nothing is owed."""
        with _lent(self.pool) as db:
            cursor = db.cursor(row_factory=dict_row)
            cursor.execute(_OWED_LANDING, (user_id, connection_id))
            return _owed(cursor.fetchone())

    @contextmanager
    def landing(self, owed: OwedLanding) -> Iterator[tuple[Any, OwedLanding | None]]:
        """That landing again, under the assignment locks and the locks of the
        Business file's owner. None when nothing is owed any more. The
        transaction's start, the locks and the read cost one round trip."""
        user_id = owed.file.user_id
        with _lent(self.pool) as db:
            cursor = db.cursor(row_factory=dict_row)
            with db.pipeline():
                Cursor(db).execute("begin")
                lock_owner(db, user_id)
                lock_sources(db, user_id)
                lock_owner(db, owed.owner)
                lock_sources(db, owed.owner)
                cursor.execute(
                    _OWED_LANDING + " for update of h",
                    (user_id, owed.file.assigned_connection_id),
                )
            yield db, _owed(cursor.fetchone())
            db.commit()

    def settle(
        self,
        *,
        user_id: str,
        held_id: str,
        business_id: str,
        connection_id: str,
        now: datetime,
    ) -> bool:
        with self.assignment(user_id, held_id) as (db, row):
            if row is None or row.state not in ("held", "pending"):
                return False
            source = db.execute(
                "select c.lease_until,d.source_path,d.rebuilt_path from public.financial_source_connections c join public.financial_document_extractions d on d.connection_id=c.id and d.user_id=c.user_id where c.user_id=%s and c.id=%s for update of c,d",
                (user_id, row.connection_id),
            ).fetchone()
            if source is None or source[0] is not None and source[0] > now:
                return False
            # External erasure cannot roll back with SQL. A partial erase cannot assign.
            if any(path and self.store.objects.get(path) is None for path in source[1:]):
                return False
            db.execute(
                "update public.whatsapp_held_files set state='assigned',reason=coalesce(reason,'matched'),assigned_space_id=%s,assigned_connection_id=%s,settled_at=%s where id=%s",
                (business_id, connection_id, now, held_id),
            )
            return True

    def charge(
        self, user_id: str, connection_id: str, now: datetime, business: Any
    ) -> str | None:
        with self.pool.connection() as db, db.transaction():
            lock_owner(db, user_id)
            lock_sources(db, user_id)
            active = db.execute(
                "select 1 from public.whatsapp_held_files h join public.financial_source_connections c on c.id=h.connection_id and c.user_id=h.user_id where h.user_id=%s and h.connection_id=%s and h.state in ('held','pending') and c.owner_space_id is null limit 1",
                (user_id, connection_id),
            ).fetchone()
            if active is None:
                return "document_reading_not_allowed"
            return PostgresHeldReadBudget(
                BoundPool(db), getattr(business, "settings", None)
            ).charge(user_id, now)

    def budget(self, business: Any = None) -> PostgresHeldReadBudget:
        return PostgresHeldReadBudget(self.pool, getattr(business, "settings", None))

    def expire(self, held_id: str, now: datetime, user_id: str | None = None) -> bool:
        if user_id is None:
            with self.pool.connection() as db:
                found = db.execute(
                    "select user_id::text from public.whatsapp_held_files where id=%s",
                    (held_id,),
                ).fetchone()
            if found is None:
                return False
            user_id = found[0]
        with self.assignment(user_id, held_id) as (db, row):
            if row is None or row.state != "held" or row.held_at + HELD_FILE_WAIT > now:
                return False
            draft = db.execute(
                "select d.source_path,d.rebuilt_path,c.owner_space_id,c.lease_until from public.financial_document_extractions d join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id where d.user_id=%s and d.connection_id=%s for update of c,d",
                (user_id, row.connection_id),
            ).fetchone()
            if (
                draft is None
                or draft[2] is not None
                or draft[3] is not None
                and draft[3] > now
            ):
                return False
            paths = [path for path in draft[:2] if path]
            protected = db.execute(
                "select exists(select 1 from public.whatsapp_held_files where user_id=%s and connection_id=%s and (state in ('assigned','pending') or state='held' and held_at>%s))"
                " or exists(select 1 from public.financial_document_extractions where connection_id<>%s and (source_path=any(%s) or rebuilt_path=any(%s)))"
                " or exists(select 1 from argus_private.business_custody_objects where source_path=any(%s) or destination_path=any(%s))"
                " or exists(select 1 from public.business_sources where connection_id=%s)"
                " or exists(select 1 from argus_private.account_deletion_runs where user_id=%s and status<>'done')",
                (
                    user_id,
                    row.connection_id,
                    now - HELD_FILE_WAIT,
                    row.connection_id,
                    paths,
                    paths,
                    paths,
                    paths,
                    row.connection_id,
                    user_id,
                ),
            ).fetchone()[0]
            if protected:
                return False
            PostgresDocumentStore(BoundPool(db), self.store.objects).forget(
                user_id=user_id, connection_id=row.connection_id
            )
            db.execute(
                "update public.whatsapp_held_files set state='expired',settled_at=%s where user_id=%s and connection_id=%s and state='held'",
                (now, user_id, row.connection_id),
            )
            db.execute(
                "delete from public.financial_source_connections where user_id=%s and id=%s and owner_space_id is null",
                (user_id, row.connection_id),
            )
            return True


class InMemoryHeldFiles:
    def __init__(self, store: InMemoryDocumentStore) -> None:
        self.store = store
        self.rows: dict[str, HeldFile] = {}
        store.tables.append(self.rows)
        self._lock = store.connections._lock
        self._budget: InMemoryHeldReadBudget | None = None

    def hold(
        self,
        *,
        user_id: str,
        sender_link_id: str,
        provider_message_key: bytes,
        connection_id: str,
        reason: Reason | None,
        now: datetime,
    ) -> HeldFile:
        with self._lock:
            connection = self.store.connections.get_any_scope(
                user_id=user_id, connection_id=connection_id
            )
            draft = self.store.draft(user_id=user_id, connection_id=connection_id)
            if space_id(connection.scope) is not None or draft is None:
                raise ValueError("held_file_requires_personal_draft")
            for row in self.rows.values():
                if row.provider_message_key == provider_message_key:
                    if (row.user_id, row.connection_id) != (user_id, connection_id):
                        raise ValueError("held_message_conflict")
                    return row
            if not is_held(draft) and (
                self.store.get(user_id=user_id, connection_id=connection_id) is not None
                or connection.lease_until is not None
                and connection.lease_until > now
            ):
                raise ValueError("held_file_already_read")
            marked = draft.model_copy(
                update={"resolution": {**draft.resolution, MARK: True}}
            )
            if not self.store.update(
                user_id=user_id, draft=marked, expected_version=draft.version
            ):
                raise ValueError("held_file_changed")
            row = HeldFile(
                str(uuid4()),
                user_id,
                sender_link_id,
                provider_message_key,
                connection_id,
                reason,
                now if reason is not None else None,
                state="pending" if reason is None else "held",
            )
            self.rows[row.id] = row
            return row

    def waiting_count(self, user_id: str) -> int:
        with self._lock:
            return sum(row.state == "held" for row in self.list_for_user(user_id))

    def finish(self, user_id: str, connection_id: str, reason: Reason, now: datetime) -> None:
        with self._lock:
            for row in self.list_for_user(user_id):
                if row.connection_id == connection_id and row.state in ("pending", "held"):
                    self.rows[row.id] = replace(
                        row, state="held", reason=reason, held_at=row.held_at or now
                    )

    def list_for_user(self, user_id: str) -> list[HeldFile]:
        with self._lock:
            return [row for row in self.rows.values() if row.user_id == user_id]

    def waiting_for_user(
        self, user_id: str, held_id: str | None = None
    ) -> list[WaitingFile]:
        with self._lock:
            pending = []
            for row in self.list_for_user(user_id):
                if row.state != "held" or (held_id and row.id != held_id):
                    continue
                key = {"user_id": user_id, "connection_id": row.connection_id}
                draft = self.store.draft(**key)
                if draft is not None:
                    pending.append(WaitingFile(row, draft))
            return sorted(
                pending, key=lambda item: (-item.held.held_at.timestamp(), item.held.id)
            )

    def settle(
        self,
        *,
        user_id: str,
        held_id: str,
        business_id: str,
        connection_id: str,
        now: datetime,
    ) -> bool:
        with self._lock:
            row = self.rows.get(held_id)
            if row is None or row.user_id != user_id or row.state != "held":
                return False
            source = self.store.connections.get_any_scope(
                user_id=user_id, connection_id=row.connection_id
            )
            if source.lease_until is not None and source.lease_until > now:
                return False
            if (
                self.store.source(user_id=user_id, connection_id=row.connection_id)
                is None
            ):
                return False
            rebuilt = self.store._rebuilt.get((user_id, row.connection_id))
            if rebuilt and self.store.objects.get(rebuilt[0]) is None:
                return False
            self.rows[held_id] = replace(
                row,
                state="assigned",
                assigned_space_id=business_id,
                assigned_connection_id=connection_id,
                settled_at=now,
            )
            return True

    def budget(
        self, business: InMemoryReadBudget | None = None
    ) -> InMemoryHeldReadBudget:
        with self._lock:
            if self._budget is None:
                self._budget = InMemoryHeldReadBudget(business or InMemoryReadBudget())
            return self._budget

    def expire(self, held_id: str, now: datetime) -> bool:
        with self._lock:
            row = self.rows.get(held_id)
            if row is None or row.state != "held" or row.held_at + HELD_FILE_WAIT > now:
                return False
            key = row.user_id, row.connection_id
            connection = self.store.connections.get_any_scope(
                user_id=row.user_id, connection_id=row.connection_id
            )
            if (
                space_id(connection.scope) is not None
                or connection.lease_until is not None
                and connection.lease_until > now
            ):
                return False
            if any(
                other.connection_id == row.connection_id
                and (
                    other.state in ("assigned", "pending")
                    or other.state == "held"
                    and other.held_at + HELD_FILE_WAIT > now
                )
                for other in self.rows.values()
            ):
                return False
            paths = {self.store._sources.get(key)}
            paths.update(v[0] for k, v in self.store._rebuilt.items() if k == key)
            paths.discard(None)
            if any(
                path in paths for k, path in self.store._sources.items() if k != key
            ) or any(v[0] in paths for k, v in self.store._rebuilt.items() if k != key):
                return False
            self.store.forget(user_id=row.user_id, connection_id=row.connection_id)
            for other in list(self.rows.values()):
                if other.connection_id == row.connection_id and other.state == "held":
                    self.rows[other.id] = replace(other, state="expired", settled_at=now)
            return True


_factory_lock = threading.Lock()


def held_files(store: Any) -> PostgresHeldFiles | InMemoryHeldFiles:
    if isinstance(store, PostgresDocumentStore):
        return PostgresHeldFiles(store)
    with _factory_lock:
        if not hasattr(store, "_whatsapp_held_files"):
            store._whatsapp_held_files = InMemoryHeldFiles(store)
        return store._whatsapp_held_files


def finish_failed_write(
    store: DocumentStore,
    user_id: str,
    draft: DocumentDraft,
    now: datetime,
    write: Callable[[DocumentStore], bool],
    reason: Reason = "read_failed",
) -> bool:
    """A terminal queue write must not leave a private file pending: the
    write and the held file's ``reason`` are one commit."""
    if not is_held(draft):
        return write(store)
    files = held_files(store)
    if isinstance(files, InMemoryHeldFiles):
        with store.together():
            if not write(store):
                return False
            files.finish(user_id, draft.connection_id, reason, now)
            return True
    with files.pool.connection() as db, db.transaction():
        lock_owner(db, user_id)
        lock_sources(db, user_id)
        if not write(PostgresDocumentStore(BoundPool(db), store.objects)):
            return False
        files.set_reason(db, user_id, draft.connection_id, reason, now)
        return True


def charge_read(
    store: Any, user_id: str, connection_id: str, now: datetime, business: Any
) -> str | None:
    if not load_whatsapp_settings().intake_ready:
        return "document_reading_not_allowed"
    files = held_files(store)
    if isinstance(files, PostgresHeldFiles):
        return files.charge(user_id, connection_id, now, business)
    with files._lock:
        if not any(
            row.connection_id == connection_id and row.state in ("held", "pending")
            for row in files.list_for_user(user_id)
        ):
            return "document_reading_not_allowed"
        return files.budget(business).charge(user_id, now)


class HeldFileExpiry:
    """Expires the held files nobody assigned in ``HELD_FILE_WAIT``. The documents
    worker's purge pass is its only schedule."""

    def __init__(self, pool: Any, objects: Any) -> None:
        self.files = PostgresHeldFiles(PostgresDocumentStore(pool, objects))

    def run(self, now: datetime) -> dict[str, int]:
        result = dict(expired=0, failed=0)
        if not load_whatsapp_settings().intake_ready:
            return result
        with self.files.pool.connection() as db:
            due = db.execute(
                "select id::text,user_id::text from public.whatsapp_held_files where state='held' and held_at<=%s order by held_at,id",
                (now - HELD_FILE_WAIT,),
            ).fetchall()
        for held_id, user in due:
            try:
                result["expired"] += bool(self.files.expire(held_id, now, user))
            except Exception as error:
                result["failed"] += 1
                logger.warning(
                    "Held file expiry failed; the next purge pass retries it",
                    failure_mode=type(error).__name__,
                )
        return result
