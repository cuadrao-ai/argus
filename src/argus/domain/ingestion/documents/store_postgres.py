"""Connection-fenced document drafts, preparation checkpoints and source references.

A pending reference commits before Storage writes. An interrupted upload stays
unavailable and retryable, and disconnect can find every copy. Owner locks
serialize shared object writes with last-reference deletion.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import NamedTuple

from loguru import logger
from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from argus.domain.document_geometry import ReceiptDocumentCrop
from argus.domain.ingestion.connections import DEFAULT_LEASE
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents.config import call_lease
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
    ExtractionBatch,
    ListedRead,
    PreparationJob,
)
from argus.domain.ingestion.documents.objects import (
    SourceObjects,
    SourceStorageUnavailable,
    connection_prefix,
    source_path,
    verify_content,
)
from argus.domain.ingestion.documents.store import (
    CaptureHook,
    PairRead,
    download_source,
    keep_named_type,
)
from argus.domain.postgres_connection import BorrowedConnection

_LIVE_DOCUMENTS = (
    "public.financial_document_extractions d "
    "join public.financial_source_connections c on c.id=d.connection_id "
    "and c.user_id=d.user_id where c.source='statement' "
    "and c.status <> 'disconnected'"
)


#: An extraction row ``t`` as ``stage`` writes it, until its bytes arrive.
STAGED = (
    "t.draft->>'status'='queued' and not (t.draft->>'source_available')::boolean"
    " and t.preparation_job is null"
)


class SavedHashMatch(NamedTuple):
    space_id: str
    connection_id: str
    custodian_id: str


class RebuiltCopy(NamedTuple):
    """A rebuilt image as its stored row describes it."""

    media_type: str
    size_bytes: int
    sha256: str


def lock_sources(connection, user_id: str) -> None:
    """Hold the owner's stored-object lock alone until the transaction ends.
    An erase of the owner's source objects takes it, and so does every write
    that is not a capture."""

    connection.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"document_sources:{user_id}",),
    )


def lock_source(connection, user_id: str, path: str) -> None:
    """Hold one object alone and the owner's lock shared until the transaction
    ends, in one round trip. Captures of different files run together; an
    erase, which takes the owner's lock alone, waits for them and they for it."""

    connection.execute(
        "select pg_advisory_xact_lock_shared(hashtextextended(%s,0)),"
        " pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"document_sources:{user_id}", f"document_source:{path}"),
    )


def named(connection: Connection, path: str) -> bool:
    """Whether a stored row names the object at ``path``. An erase leaves it."""

    return connection.execute(
        "select exists(select 1 from public.financial_document_extractions"
        " where source_path=%s or rebuilt_path=%s)"
        " or exists(select 1 from argus_private.business_custody_objects"
        " where source_path=%s or destination_path=%s)",
        (path,) * 4,
    ).fetchone()[0]


def reading_sql(alias: str = "d") -> str:
    """The reading of the ``financial_document_extractions`` row under
    ``alias``, in SQL: the one made with the other file while the file is
    joined to it (``pair_read``), its own ``batch`` otherwise."""

    return (
        f"(case when {alias}.pair_read is not null"
        f" then {alias}.pair_read->'batch' else {alias}.batch end)"
    )


#: A ``ListedRead`` of the reading ``r.reading``, in SQL.
_LISTED_READ = (
    "jsonb_build_object("
    "'receipt',case when jsonb_typeof(r.reading->'receipt')='object' then jsonb_build_object("
    "'merchant',r.reading#>'{receipt,merchant}','occurred_on',r.reading#>'{receipt,occurred_on}') end,"
    "'issues',(select coalesce(jsonb_agg(jsonb_build_object('code',issue->'code') order by place),'[]'::jsonb)"
    " from jsonb_array_elements(r.reading->'issues') with ordinality as listed(issue,place)),"
    "'entered_by',r.reading#>'{metadata,entered_by}')"
)


class PostgresDocumentStore:
    def __init__(self, pool: ConnectionPool, objects: SourceObjects) -> None:
        self._pool = pool
        self.objects = objects

    @property
    def connections(self) -> PostgresConnectionRepository:
        return PostgresConnectionRepository(self._pool)

    @contextmanager
    def together(self) -> Iterator[PostgresDocumentStore]:
        """One transaction on one connection. A store that a caller's
        transaction already lends its connection to is that unit itself."""
        if not isinstance(self._pool, ConnectionPool):
            yield self
            return
        with self._pool.connection() as db, db.transaction():
            yield PostgresDocumentStore(BorrowedConnection(db), self.objects)

    def _read(self, user_id: str, connection_id: str, *columns: str) -> tuple | None:
        from psycopg import sql

        with self._pool.connection() as connection:
            return connection.execute(
                sql.SQL(
                    "select {} from public.financial_document_extractions d join "
                    "public.financial_source_connections c on c.id=d.connection_id "
                    "where d.user_id=%s and d.connection_id=%s and c.user_id=%s "
                    "and c.source='statement' and c.status <> 'disconnected'"
                ).format(
                    sql.SQL(",").join(sql.Identifier("d", column) for column in columns)
                ),
                (user_id, connection_id, user_id),
            ).fetchone()

    def get(self, *, user_id: str, connection_id: str) -> ExtractionBatch | None:
        row = self._reading(user_id, connection_id, reading_sql())
        return (
            ExtractionBatch.model_validate(row[0]) if row and row[0] is not None else None
        )

    def saved_hash(
        self, db: Connection, digest: str, spaces: list[str]
    ) -> SavedHashMatch | None:
        if not spaces:
            return None
        row = db.execute(
            "select c.owner_space_id::text,c.id::text,c.user_id::text"
            " from public.financial_source_connections c"
            " join public.financial_document_extractions d on (d.connection_id,d.user_id)=(c.id,c.user_id)"
            " where c.source='statement' and c.status<>'disconnected' and c.owner_space_id=any(%s::uuid[])"
            " and coalesce(d.source_sha256,d.draft->>'sha256')=%s and d.batch is not null"
            " order by c.created_at,c.id limit 1 for share of c,d",
            (spaces, digest),
        ).fetchone()
        return SavedHashMatch(*row) if row else None

    def pair(self, *, user_id: str, connection_id: str) -> PairRead | None:
        row = self._reading(
            user_id, connection_id,
            "d.pair_read, case when d.pair_read is not null then ("
            "select coalesce(original.batch->'receipt_documents'->(f.document_index-1),'{}')"
            " from public.business_sources s"
            " join public.business_draft_sources l"
            " on l.source_id=s.id and l.space_id=s.space_id and l.receipt_part"
            " join public.business_receipt_documents f"
            " on f.child_draft_id=l.draft_id and f.space_id=l.space_id"
            " left join public.financial_source_connections c0"
            " on c0.id=(d.pair_read->>'other')::uuid"
            " and c0.owner_space_id=f.space_id and c0.user_id=d.user_id"
            " left join public.financial_document_extractions original"
            " on original.connection_id=c0.id and original.user_id=c0.user_id"
            " where s.connection_id=d.connection_id and s.space_id=c.owner_space_id"
            ") end",
        )
        if not row or row[0] is None:
            return None
        try:
            crop = ReceiptDocumentCrop.model_validate({
                key: row[1].get(key) for key in ("page", "area")
            }) if row[1] is not None else None
        except ValidationError:
            raise DocumentExtractionError("document_source_unavailable") from None
        return PairRead(row[0]["id"], row[0]["other"], row[0]["leads"], crop)

    def _reading(self, user_id: str, connection_id: str, reading: str) -> tuple | None:
        with self._pool.connection() as connection:
            return connection.execute(
                f"select {reading} from public.financial_document_extractions d join "
                "public.financial_source_connections c on c.id=d.connection_id "
                "where d.user_id=%s and d.connection_id=%s and c.user_id=%s "
                "and c.source='statement' and c.status <> 'disconnected'",
                (user_id, connection_id, user_id),
            ).fetchone()

    def listed_reads(
        self, *, user_id: str, connection_ids: Sequence[str]
    ) -> dict[str, tuple[DocumentDraft | None, ListedRead | ExtractionBatch | None]]:
        if not connection_ids:
            return {}
        with self._pool.connection() as connection:
            rows = connection.execute(
                "select d.connection_id::text,d.draft,"
                "case when d.draft->>'error_code' is not null then r.reading end,"
                "case when d.draft->>'error_code' is null and jsonb_typeof(r.reading)='object'"
                f" then {_LISTED_READ} end"
                " from public.financial_document_extractions d"
                " join public.financial_source_connections c on c.id=d.connection_id"
                f" cross join lateral (select {reading_sql()} as reading) r"
                " where d.user_id=%s and d.connection_id=any(%s::uuid[]) and c.user_id=%s"
                " and c.source='statement' and c.status <> 'disconnected'",
                (user_id, list(connection_ids), user_id),
            ).fetchall()
        return {
            connection_id: (
                DocumentDraft.model_validate(draft) if draft is not None else None,
                ExtractionBatch.model_validate(whole)
                if whole is not None
                else ListedRead.model_validate(listed)
                if listed is not None
                else None,
            )
            for connection_id, draft, whole, listed in rows
        }

    def earliest_saved(self, *, space_id: str, sha256: str) -> datetime | None:
        """When these bytes were first saved in this Business, by anyone, or None."""

        with self._pool.connection() as connection:
            row = connection.execute(
                "select min(d.created_at) from public.financial_document_extractions d "
                "join public.financial_source_connections c on c.id=d.connection_id "
                "where c.owner_space_id=%s and d.source_sha256=%s and d.draft is not null "
                "and c.source='statement' and c.status <> 'disconnected'",
                (space_id, sha256),
            ).fetchone()
            return row[0] if row else None

    def draft(self, *, user_id: str, connection_id: str) -> DocumentDraft | None:
        row = self._read(user_id, connection_id, "draft")
        return (
            DocumentDraft.model_validate(row[0]) if row and row[0] is not None else None
        )

    @contextmanager
    def _locked(self, user_id: str, path: str | None = None) -> Iterator:
        """The owner's objects held alone, or with ``path`` only that object."""

        with self._pool.connection() as connection, connection.transaction():
            if path is None:
                lock_sources(connection, user_id)
            else:
                lock_source(connection, user_id, path)
            yield connection

    @staticmethod
    def _live(connection, user_id: str, connection_id: str) -> bool:
        return (
            connection.execute(
                "select id from public.financial_source_connections where id=%s "
                "and user_id=%s and source='statement' and status <> 'disconnected' "
                "and not exists (select 1 from argus_private.account_deletion_runs "
                "where user_id=%s) for update",
                (connection_id, user_id, user_id),
            ).fetchone()
            is not None
        )

    def source(self, *, user_id: str, connection_id: str) -> bytes | None:
        row = self._read(user_id, connection_id, "source_path", "source_bytes", "draft")
        if row is None:
            return None
        path, legacy, draft = row
        if draft and not draft.get("source_available", True):
            return None
        if path is not None:
            return self.objects.get(path)
        content = bytes(legacy) if legacy is not None else None
        if content is not None:
            logger.info("document_original_read caller=source_inline_reader")
        return verify_content(content, (draft or {}).get("sha256", ""))

    def download_source(
        self, *, user_id: str, connection_id: str
    ) -> tuple[str, bytes] | None:
        return download_source(self, user_id=user_id, connection_id=connection_id)

    def rebuilt(self, *, user_id: str, connection_id: str) -> tuple[str, bytes] | None:
        row = self._read(
            user_id, connection_id, "rebuilt_path", "rebuilt_media_type", "rebuilt_sha256"
        )
        if row is None or row[0] is None:
            return None
        path, media_type, digest = row
        content = verify_content(self.objects.get(path), digest)
        return (media_type, content) if content is not None else None

    def save_rebuilt(
        self, *, user_id: str, connection_id: str, content: bytes, media_type: str
    ) -> bool:
        from argus.domain.ingestion.documents.config import (
            SOURCE_MAX_BYTES,
            SOURCE_MEDIA_TYPES,
        )

        if (
            not content
            or len(content) > SOURCE_MAX_BYTES
            or media_type not in SOURCE_MEDIA_TYPES
        ):
            raise ValueError("invalid rebuilt copy")
        digest = hashlib.sha256(content).hexdigest()
        with self._locked(user_id) as connection:
            if not self._live(connection, user_id, connection_id):
                return False
            row = connection.execute(
                "select draft->>'sha256',rebuilt_sha256,rebuilt_media_type "
                "from public.financial_document_extractions "
                "where user_id=%s and connection_id=%s",
                (user_id, connection_id),
            ).fetchone()
            if row is None or not row[0]:
                return False
            if row[1] is not None and (row[1], row[2]) != (digest, media_type):
                raise SourceStorageUnavailable("rebuilt_copy_conflict")
            path = source_path(user_id=user_id, sha256=row[0], kind="rebuilt")
            connection.execute(
                "update public.financial_document_extractions set rebuilt_bucket=%s,"
                "rebuilt_path=%s,rebuilt_media_type=%s,rebuilt_size_bytes=%s,rebuilt_sha256=%s "
                "where user_id=%s and connection_id=%s",
                (
                    self.objects.bucket,
                    path,
                    media_type,
                    len(content),
                    digest,
                    user_id,
                    connection_id,
                ),
            )
        with self._locked(user_id) as connection:
            if not self._live(connection, user_id, connection_id):
                return False
            retained = connection.execute(
                "select 1 from public.financial_document_extractions "
                "where user_id=%s and connection_id=%s and rebuilt_path=%s and rebuilt_sha256=%s",
                (user_id, connection_id, path, digest),
            ).fetchone()
            if retained is None:
                return False
            self.objects.put(path, content, media_type)
        return True

    def capture(
        self,
        *,
        user_id: str,
        draft: DocumentDraft,
        content: bytes,
        on_capture: CaptureHook | None = None,
        read_person_id: str | None = None,
    ) -> bool:
        connection_id = draft.connection_id
        digest = hashlib.sha256(content).hexdigest()
        verify_content(content, draft.sha256)
        path = source_path(user_id=user_id, sha256=digest)
        # Commit the reference before the external write so disconnect can find
        # a copy left by a process crash. Availability stays false until upload.
        with self._locked(user_id, path) as connection:
            if not self._live(connection, user_id, connection_id):
                self._forget(connection, user_id, connection_id)
                return False
            kept = connection.execute(
                "insert into public.financial_document_extractions "
                "(connection_id,user_id,draft,created_at,read_person_id) values (%s,%s,%s,%s,%s) "
                "on conflict (connection_id) do update set "
                "read_person_id=case when financial_document_extractions.draft is null "
                "then excluded.read_person_id else financial_document_extractions.read_person_id end, "
                "draft=coalesce(financial_document_extractions.draft, case "
                "when financial_document_extractions.batch is not null then "
                'excluded.draft || \'{"status":"review_ready"}\'::jsonb else excluded.draft end) '
                "returning draft->>'document_type'",
                (
                    connection_id,
                    user_id,
                    Jsonb(
                        draft.model_copy(update={"source_available": False}).model_dump(
                            mode="json"
                        )
                    ),
                    draft.created_at,
                    read_person_id,
                ),
            ).fetchone()
            keep_named_type(kept[0], draft.document_type)
            connection.execute(
                "update public.financial_document_extractions set "
                "source_bucket=%s,source_path=%s,source_media_type=%s,"
                "source_size_bytes=%s,source_sha256=%s "
                "where connection_id=%s and source_path is null and source_bytes is null",
                (
                    self.objects.bucket,
                    path,
                    draft.media_type,
                    len(content),
                    digest,
                    connection_id,
                ),
            )
        with self._locked(user_id, path) as connection:
            if not self._live(connection, user_id, connection_id):
                self._forget(connection, user_id, connection_id)
                return False
            row = connection.execute(
                "select source_path,source_bytes,source_sha256 from "
                "public.financial_document_extractions where connection_id=%s and user_id=%s",
                (connection_id, user_id),
            ).fetchone()
            if row is None:
                return False
            if row[0] is not None:
                verify_content(content, row[2])
                self.objects.put(row[0], content, draft.media_type)
            if on_capture is not None:
                on_capture(connection, connection_id)
            if draft.source_available:
                connection.execute(
                    "update public.financial_document_extractions set draft=draft || "
                    "jsonb_build_object('source_available',true) where connection_id=%s",
                    (connection_id,),
                )
        return True

    def stage(
        self,
        db: Connection,
        *,
        user_id: str,
        draft: DocumentDraft,
        rebuilt: RebuiltCopy | None,
        read_person_id: str | None = None,
    ) -> None:
        """A document's row on the caller's transaction, unavailable until a copy
        inside the bucket supplies its bytes."""
        db.execute(
            "insert into public.financial_document_extractions (connection_id,user_id,"
            "draft,created_at,source_bucket,source_path,source_media_type,"
            "source_size_bytes,source_sha256,rebuilt_bucket,rebuilt_path,"
            "rebuilt_media_type,rebuilt_size_bytes,rebuilt_sha256,read_person_id)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                draft.connection_id,
                user_id,
                Jsonb(
                    draft.model_copy(update={"source_available": False}).model_dump(
                        mode="json"
                    )
                ),
                draft.created_at,
                self.objects.bucket,
                source_path(user_id=user_id, sha256=draft.sha256),
                draft.media_type,
                draft.size_bytes,
                draft.sha256,
                self.objects.bucket if rebuilt else None,
                source_path(user_id=user_id, sha256=draft.sha256, kind="rebuilt")
                if rebuilt
                else None,
                rebuilt.media_type if rebuilt else None,
                rebuilt.size_bytes if rebuilt else None,
                rebuilt.sha256 if rebuilt else None,
                read_person_id,
            ),
        )

    def update(
        self,
        *,
        user_id: str,
        draft: DocumentDraft,
        expected_version: int,
        holder: str | None = None,
        claim: str | None = None,
        unstarted: bool = False,
        read_person_id: str | None = None,
    ) -> bool:
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "select lease_holder,lease_until from public.financial_source_connections "
                "where id=%s and user_id=%s and source='statement' and status <> 'disconnected' for update",
                (draft.connection_id, user_id),
            ).fetchone()
            if row is None or (
                holder is not None
                and (row[0] != holder or row[1] is None or row[1] <= draft.updated_at)
            ):
                return False
            if (
                draft.error_code == "document_preparation_interrupted"
                and row[1] is not None
                and row[1] > draft.updated_at
            ):
                return False
            if claim is not None:
                changed = connection.execute(
                    "update public.financial_document_extractions set draft=%s, "
                    "preparation_job=preparation_job || '{\"claimed\": true}'::jsonb "
                    "where connection_id=%s and user_id=%s "
                    "and (draft->>'version')::integer=%s "
                    "and preparation_job->>'attempt_id' = %s returning connection_id",
                    (
                        Jsonb(draft.model_dump(mode="json")),
                        draft.connection_id,
                        user_id,
                        expected_version,
                        claim,
                    ),
                ).fetchone()
                return changed is not None
            changed = connection.execute(
                "update public.financial_document_extractions set draft=%s, "
                "read_person_id=coalesce(%s::uuid,read_person_id) "
                "where connection_id=%s and user_id=%s and (draft->>'version')::integer=%s "
                "and (not %s or (preparation_job->>'draft_version')::integer "
                "is distinct from %s) returning connection_id",
                (
                    Jsonb(draft.model_dump(mode="json")),
                    read_person_id,
                    draft.connection_id,
                    user_id,
                    expected_version,
                    unstarted,
                    expected_version,
                ),
            ).fetchone()
        return changed is not None

    def save(
        self,
        *,
        user_id: str,
        connection_id: str,
        holder: str,
        now: datetime,
        batch: ExtractionBatch,
        pair: str | None = None,
    ) -> bool:
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "select id from public.financial_source_connections "
                "where id=%s and user_id=%s and source='statement' "
                "and status <> 'disconnected' and lease_holder=%s and lease_until > %s for update",
                (connection_id, user_id, holder, now),
            ).fetchone()
            if row is None:
                return False
            standing = connection.execute(
                "select pair_read->>'id' from public.financial_document_extractions "
                "where connection_id=%s and user_id=%s for update",
                (connection_id, user_id),
            ).fetchone()
            if (standing[0] if standing else None) != pair:
                return False
            reading = Jsonb(batch.model_dump(mode="json"))
            if pair is not None:
                connection.execute(
                    "update public.financial_document_extractions "
                    "set pair_read=pair_read || jsonb_build_object('batch',%s::jsonb) "
                    "where connection_id=%s and user_id=%s and pair_read->'batch' is null",
                    (reading, connection_id, user_id),
                )
                return True
            connection.execute(
                "insert into public.financial_document_extractions "
                "(connection_id,user_id,batch,created_at) values (%s,%s,%s,%s) "
                "on conflict (connection_id) do update set batch=excluded.batch "
                "where financial_document_extractions.batch is null",
                (connection_id, user_id, reading, now),
            )
        return True

    def forget(self, *, user_id: str, connection_id: str) -> None:
        with self._locked(user_id) as connection:
            self._forget(connection, user_id, connection_id)

    def drop_unnamed(self, *, user_id: str, paths: Iterable[str]) -> None:
        """Erase each of the owner's objects that no stored row names."""
        with self._locked(user_id) as connection:
            for path in paths:
                if not named(connection, path):
                    self.objects.remove(path)

    def _forget(self, connection, user_id: str, connection_id: str) -> None:
        # The row remains until erasure succeeds, so retry has the same paths.
        row = connection.execute(
            "select source_path,rebuilt_path from public.financial_document_extractions "
            "where user_id=%s and connection_id=%s",
            (user_id, connection_id),
        ).fetchone()
        for path in row or ():
            if path is None:
                continue
            other = connection.execute(
                "select 1 from public.financial_document_extractions "
                "where user_id=%s and connection_id<>%s "
                "and (source_path=%s or rebuilt_path=%s) limit 1",
                (user_id, connection_id, path, path),
            ).fetchone()
            if other is None:
                self.objects.remove(path)
        self.objects.delete(
            connection_prefix(user_id=user_id, connection_id=connection_id)
        )
        connection.execute(
            "delete from public.financial_document_extractions where user_id=%s and connection_id=%s",
            (user_id, connection_id),
        )

    def owner(self, *, connection_id: str) -> str | None:
        with self._pool.connection() as connection:
            row = connection.execute(
                "select d.user_id::text from public.financial_document_extractions d "
                "join public.financial_source_connections c on c.id=d.connection_id "
                "and c.user_id=d.user_id where d.connection_id=%s "
                "and c.source='statement' and c.status <> 'disconnected'",
                (connection_id,),
            ).fetchone()
        return row[0] if row else None

    def job(self, *, user_id: str, connection_id: str) -> PreparationJob | None:
        row = self._read(user_id, connection_id, "preparation_job")
        return (
            PreparationJob.model_validate(row[0]) if row and row[0] is not None else None
        )

    def pending(self, *, now: datetime, limit: int) -> list[tuple[str, str]]:
        from argus.domain.ingestion.documents.jobs import READ_DEADLINE

        with self._pool.connection() as connection:
            rows = connection.execute(
                "select d.user_id::text, d.connection_id::text "
                "from public.financial_document_extractions d "
                "join public.financial_source_connections c on c.id=d.connection_id "
                "and c.user_id=d.user_id where c.source='statement' "
                "and c.status <> 'disconnected' "
                "and (d.draft->>'status' in "
                "('queued','preparing') or (d.draft->>'status'='needs_attention' "
                "and (d.preparation_job->>'retry')::boolean)) "
                "and not coalesce(d.draft->>'status'='queued' "
                "and (d.draft->>'source_available')::boolean "
                "and (d.preparation_job->>'draft_version')::integer="
                "(d.draft->>'version')::integer "
                "and d.preparation_job->>'dispatched_at' is null "
                "and coalesce((d.preparation_job->>'asked_at')::timestamptz, "
                "(d.draft->>'updated_at')::timestamptz) > %s, false) "
                "order by d.created_at, d.connection_id limit %s",
                (now - READ_DEADLINE, limit),
            ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def refused_before(
        self, *, before: Mapping[str, datetime]
    ) -> list[tuple[str, str, int]]:
        if not before:
            return []
        from argus.domain.business.read_budget import HELD_READ_REFUSAL
        from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings

        before = dict(before)
        if not load_whatsapp_settings().intake_ready:
            before.pop(HELD_READ_REFUSAL, None)
        if not before:
            return []
        held = (
            " or (d.draft->'resolution'->>'whatsapp_held'='true' and exists("
            "select 1 from public.whatsapp_held_files h where h.user_id=d.user_id"
            " and h.connection_id=d.connection_id and h.state='held'))"
            if HELD_READ_REFUSAL in before else ""
        )
        # ``financial_document_extractions_refused_idx`` holds only these rows.
        refused = " or ".join(
            "(d.draft->>'error_code'=%s and (d.draft->>'updated_at')::timestamptz < %s)"
            for _ in before
        )
        with self._pool.connection() as connection:
            rows = connection.execute(
                "select d.user_id::text, d.connection_id::text, "
                f"(d.draft->>'version')::integer from {_LIVE_DOCUMENTS} "
                f"and (c.owner_space_id is not null{held}) and d.draft->>'status'='saved' "
                f"and (d.draft->>'source_available')::boolean and ({refused}) "
                "order by d.created_at, d.connection_id",
                [value for pair in before.items() for value in pair],
            ).fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def pull(self, *, now: datetime, cap: int) -> tuple[str, str] | None:
        from argus.domain.ingestion.documents.pull_postgres import PULL

        with self._pool.connection() as connection, connection.transaction():
            connection.execute(
                "select pg_advisory_xact_lock(hashtextextended('document_read_pull',0))"
            )
            row = connection.execute(
                PULL, {"now": now, "cap": cap, "fresh": now - DEFAULT_LEASE}
            ).fetchone()
        return (row[0], row[1]) if row else None

    def advance(
        self,
        *,
        user_id: str,
        connection_id: str,
        now: datetime,
        expected_attempt_id: str | None,
        job: PreparationJob,
        draft: DocumentDraft | None = None,
        unmarked: bool = False,
    ) -> bool:
        # A new attempt without a draft write must still match the draft version.
        version = (
            draft.version - 1
            if draft
            else job.draft_version
            if job.attempt_id != expected_attempt_id
            else None
        )
        with self._pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "select lease_until from public.financial_source_connections "
                "where id=%s and user_id=%s and source='statement' "
                "and status <> 'disconnected' for update",
                (connection_id, user_id),
            ).fetchone()
            if row is None or (row[0] is not None and row[0] > now):
                return False
            changed = connection.execute(
                "update public.financial_document_extractions "
                "set preparation_job=%s, draft=coalesce(%s::jsonb, draft) "
                "where connection_id=%s and user_id=%s and draft is not null "
                "and preparation_job->>'attempt_id' is not distinct from %s::text "
                "and (not %s or preparation_job->>'provider_call_started_at' is null) "
                "and (%s::integer is null or (draft->>'version')::integer=%s) "
                "returning connection_id",
                (
                    Jsonb(job.model_dump(mode="json")),
                    Jsonb(draft.model_dump(mode="json")) if draft else None,
                    connection_id,
                    user_id,
                    expected_attempt_id,
                    unmarked,
                    version,
                    version,
                ),
            ).fetchone()
        return changed is not None

    def mark_provider_call(
        self,
        *,
        user_id: str,
        connection_id: str,
        attempt_id: str,
        holder: str,
        now: datetime,
    ) -> bool:
        with self._pool.connection() as connection, connection.transaction():
            leased = connection.execute(
                "update public.financial_source_connections set lease_until=%s "
                "where id=%s and user_id=%s and source='statement' "
                "and status <> 'disconnected' and lease_holder=%s and lease_until > %s "
                "returning id",
                (now + call_lease(), connection_id, user_id, holder, now),
            ).fetchone()
            if leased is None:
                return False
            marked = connection.execute(
                "update public.financial_document_extractions set preparation_job="
                "preparation_job || jsonb_build_object('provider_call_started_at', "
                "%s::timestamptz, 'provider_calls', "
                "coalesce((preparation_job->>'provider_calls')::integer, 0) + 1) "
                "where connection_id=%s and user_id=%s "
                "and preparation_job->>'attempt_id' = %s returning connection_id",
                (now, connection_id, user_id, attempt_id),
            ).fetchone()
        return marked is not None
