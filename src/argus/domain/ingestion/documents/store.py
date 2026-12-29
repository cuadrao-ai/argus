"""Owner-scoped source drafts and immutable preparation checkpoints."""

from __future__ import annotations

import hashlib
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from argus.domain.document_geometry import ReceiptDocumentCrop
from argus.domain.ingestion.connections import (
    DEFAULT_LEASE,
    LIVE,
    ConnectionNotFound,
    ConnectionRepository,
    InMemoryConnectionRepository,
)
from argus.domain.ingestion.documents.config import call_lease
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ListedRead,
    PreparationJob,
)
from argus.domain.ingestion.documents.objects import (
    IMAGE_MEDIA_TYPES,
    InMemorySourceObjects,
    SourceObjects,
    SourceStorageUnavailable,
    connection_prefix,
    source_path,
    verify_content,
)

# Runs inside the transaction that saves a captured document, with that
# connection and the document id: a ledger row that must not outlive a failed
# save, or be missing from a successful one, is written through it.
CaptureHook = Callable[[Any, str], None]


@dataclass(frozen=True)
class PairRead:
    """A file read together with another file as one receipt. ``id`` names
    this joining of the two, ``other`` is the other file, and ``leads`` says
    this file's pages come first. While it stands, the file's reading is the
    one made of both files; its own reading is kept beside it, untouched."""

    id: str
    other: str
    leads: bool
    crop: ReceiptDocumentCrop | None = None


class DocumentTypeConflict(Exception):
    """A capture named the other type for bytes already saved."""


def keep_named_type(stored: str | None, named: str | None) -> None:
    """The same bytes keep a named type from the first save. A store calls
    this inside the capture that holds the file, so two captures at once get
    the answer they would get one after the other."""

    if named is not None and stored is not None and stored != named:
        raise DocumentTypeConflict


class DocumentStore(Protocol):
    #: The connection rows, read and written where this store reads and writes.
    connections: ConnectionRepository

    def together(self) -> AbstractContextManager[DocumentStore]:
        """One commit for every write on the store this yields, or none of them."""
        ...

    def get(self, *, user_id: str, connection_id: str) -> ExtractionBatch | None:
        """The file's reading: the one made with the other file while a
        ``PairRead`` stands, its own otherwise."""
        ...

    def pair(self, *, user_id: str, connection_id: str) -> PairRead | None: ...
    def draft(self, *, user_id: str, connection_id: str) -> DocumentDraft | None: ...
    def listed_reads(
        self, *, user_id: str, connection_ids: Sequence[str]
    ) -> dict[str, tuple[DocumentDraft | None, ListedRead | ExtractionBatch | None]]:
        """Each upload's stored draft and what a list row uses of its reading.
        The reading comes whole where the draft records an error: only such a
        read can wait for its hand-off, and why it waits is read from all of it."""
        ...

    def earliest_saved(self, *, space_id: str, sha256: str) -> datetime | None: ...
    def source(self, *, user_id: str, connection_id: str) -> bytes | None: ...
    def download_source(
        self, *, user_id: str, connection_id: str
    ) -> tuple[str, bytes] | None: ...
    def rebuilt(
        self, *, user_id: str, connection_id: str
    ) -> tuple[str, bytes] | None: ...
    def save_rebuilt(
        self, *, user_id: str, connection_id: str, content: bytes, media_type: str
    ) -> bool: ...
    def capture(
        self,
        *,
        user_id: str,
        draft: DocumentDraft,
        content: bytes,
        on_capture: CaptureHook | None = None,
        read_person_id: str | None = None,
    ) -> bool: ...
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
        """With ``claim``, the same write requires that attempt to be current
        and records that it claimed the draft. With ``unstarted``, it requires
        that no attempt is recorded for ``expected_version``."""
        ...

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
        """Keep the first reading saved. ``pair`` is the ``PairRead`` the
        reading was made under, None for the file read alone. False when the
        lease is lost, or when the file was joined or separated since: that
        reading belongs to no read the file still has."""
        ...

    def forget(self, *, user_id: str, connection_id: str) -> None: ...
    def owner(self, *, connection_id: str) -> str | None: ...
    def job(self, *, user_id: str, connection_id: str) -> PreparationJob | None: ...
    def pending(self, *, now: datetime, limit: int) -> list[tuple[str, str]]:
        """Sweep candidates, excluding available, untaken attempts before the deadline."""
        ...

    def refused_before(
        self, *, before: Mapping[str, datetime]
    ) -> list[tuple[str, str, int]]:
        """Business receipts saved unread, with their source, under one of
        ``before``'s error codes since before that code's instant: owner,
        connection and draft version, oldest first."""
        ...

    def pull(self, *, now: datetime, cap: int) -> tuple[str, str] | None:
        """Dispatch a waiting attempt to the person with the fewest active reads,
        longest since their waiting head or last turn on a tie, and return its
        connection and attempt ids, or ``None`` when nothing waits or ``cap``
        reads already run. An attempt whose ``not_before`` is still ahead is
        not waiting yet. A read is any live lease on a queued or preparing
        draft, and any attempt dispatched for a queued draft within one lease
        window, so the cap holds across workers and every other path to a read.
        Two callers never take the same attempt."""
        ...

    def mark_provider_call(
        self,
        *,
        user_id: str,
        connection_id: str,
        attempt_id: str,
        holder: str,
        now: datetime,
    ) -> bool:
        """Record that ``attempt_id`` may now reach the provider, count the
        call and renew the lease, only while ``holder`` holds it and the
        attempt is current."""
        ...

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
        """Replace the job (and draft) only while no lease is live and the current
        attempt is ``expected_attempt_id``. With a draft, its version moves by
        one; installing a new attempt without one requires the draft to still be
        the version that attempt is for. ``unmarked`` also requires the current
        attempt never to have marked a provider call."""
        ...


def download_source(
    store: DocumentStore, *, user_id: str, connection_id: str
) -> tuple[str, bytes] | None:
    draft = store.draft(user_id=user_id, connection_id=connection_id)
    if draft is None:
        return None
    if draft.media_type in IMAGE_MEDIA_TYPES:
        return store.rebuilt(user_id=user_id, connection_id=connection_id)
    content = store.source(user_id=user_id, connection_id=connection_id)
    return (draft.media_type, content) if content is not None else None


class InMemoryDocumentStore:
    def __init__(
        self,
        connections: InMemoryConnectionRepository,
        objects: SourceObjects | None = None,
    ) -> None:
        self.connections = connections
        self.objects = objects if objects is not None else InMemorySourceObjects()
        self._rows: dict[tuple[str, str], str] = {}
        self._drafts: dict[tuple[str, str], str] = {}
        self._sources: dict[tuple[str, str], str] = {}
        self._rebuilt: dict[tuple[str, str], tuple[str, str, str]] = {}
        self._jobs: dict[tuple[str, str], str] = {}
        self._read_people: dict[tuple[str, str], str] = {}
        self._last_turn: dict[str, datetime] = {}
        #: The files read together with another, set by whoever joins them.
        self.pairs: dict[tuple[str, str], PairRead] = {}
        self._pair_rows: dict[tuple[str, str], tuple[str, str]] = {}
        self._lock = threading.RLock()
        #: Every table ``together`` puts back when a write inside it fails.
        self.tables: list[dict] = [connections._rows]
        self.tables += [table for table in vars(self).values() if isinstance(table, dict)]

    @contextmanager
    def together(self) -> Iterator[InMemoryDocumentStore]:
        with self.connections._lock, self._lock:
            kept = [dict(table) for table in self.tables]
            try:
                yield self
            except BaseException:
                for table, rows in zip(self.tables, kept, strict=True):
                    table.clear()
                    table.update(rows)
                raise

    def _live(
        self,
        user_id: str,
        connection_id: str,
        holder: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        try:
            row = self.connections.get_any_scope(
                user_id=user_id, connection_id=connection_id
            )
        except ConnectionNotFound:
            return False
        return (
            row.source == "statement"
            and row.status in LIVE
            and (
                holder is None
                or (
                    row.lease_holder == holder
                    and row.lease_until is not None
                    and now is not None
                    and row.lease_until > now
                )
            )
        )

    def get(self, *, user_id: str, connection_id: str) -> ExtractionBatch | None:
        with self.connections._lock, self._lock:
            if not self._live(user_id, connection_id):
                return None
            key = (user_id, connection_id)
            pair = self.pairs.get(key)
            if pair is None:
                raw = self._rows.get(key)
            else:
                saved = self._pair_rows.get(key)
                raw = saved[1] if saved is not None and saved[0] == pair.id else None
            return ExtractionBatch.model_validate_json(raw) if raw is not None else None

    def pair(self, *, user_id: str, connection_id: str) -> PairRead | None:
        with self.connections._lock, self._lock:
            if not self._live(user_id, connection_id):
                return None
            return self.pairs.get((user_id, connection_id))

    def draft(self, *, user_id: str, connection_id: str) -> DocumentDraft | None:
        with self.connections._lock, self._lock:
            raw = (
                self._drafts.get((user_id, connection_id))
                if self._live(user_id, connection_id)
                else None
            )
            return DocumentDraft.model_validate_json(raw) if raw is not None else None

    def listed_reads(
        self, *, user_id: str, connection_ids: Sequence[str]
    ) -> dict[str, tuple[DocumentDraft | None, ListedRead | ExtractionBatch | None]]:
        found = {}
        for connection_id in connection_ids:
            draft = self.draft(user_id=user_id, connection_id=connection_id)
            read = self.get(user_id=user_id, connection_id=connection_id)
            if read is not None and (draft is None or draft.error_code is None):
                read = ListedRead.model_validate(read, from_attributes=True)
            if draft is not None or read is not None:
                found[connection_id] = (draft, read)
        return found

    def earliest_saved(self, *, space_id: str, sha256: str) -> datetime | None:
        """When these bytes were first saved in this Business, by anyone, or
        None: a Business keeps one receipt per person and file, so the same
        file from two people is two documents that share this answer."""

        from argus.domain.owner_scope import space_id as scope_space

        with self.connections._lock, self._lock:
            found: datetime | None = None
            for (user_id, connection_id), raw in self._drafts.items():
                if not self._live(user_id, connection_id):
                    continue
                row = self.connections.get_any_scope(
                    user_id=user_id, connection_id=connection_id
                )
                if scope_space(row.scope) != space_id:
                    continue
                draft = DocumentDraft.model_validate_json(raw)
                if draft.sha256 == sha256 and (found is None or draft.created_at < found):
                    found = draft.created_at
            return found

    def source(self, *, user_id: str, connection_id: str) -> bytes | None:
        with self.connections._lock, self._lock:
            key = (user_id, connection_id)
            raw = self._drafts.get(key)
            if not self._live(*key) or raw is None:
                return None
            draft = DocumentDraft.model_validate_json(raw)
            if draft.status == "saved" and not draft.source_available:
                return None
            path = self._sources.get(key)
            return self.objects.get(path) if path is not None else None

    def capture(
        self,
        *,
        user_id: str,
        draft: DocumentDraft,
        content: bytes,
        on_capture: CaptureHook | None = None,
        read_person_id: str | None = None,
    ) -> bool:
        # The in-memory store keeps no transaction and no ledger: the hook is
        # the Postgres store's.
        del on_capture
        verify_content(content, draft.sha256)
        with self.connections._lock, self._lock:
            if not self._live(user_id, draft.connection_id):
                return False
            key = (user_id, draft.connection_id)
            if key in self._drafts:
                keep_named_type(
                    DocumentDraft.model_validate_json(self._drafts[key]).document_type,
                    draft.document_type,
                )
            else:
                if key in self._rows:
                    draft = draft.model_copy(update={"status": "review_ready"})
                path = source_path(
                    user_id=user_id,
                    sha256=hashlib.sha256(content).hexdigest(),
                )
                self.objects.put(path, content, draft.media_type)
                self._drafts[key] = draft.model_dump_json()
                self._sources[key] = path
                if read_person_id is not None:
                    self._read_people[key] = read_person_id
            return True

    def download_source(
        self, *, user_id: str, connection_id: str
    ) -> tuple[str, bytes] | None:
        return download_source(self, user_id=user_id, connection_id=connection_id)

    def rebuilt(self, *, user_id: str, connection_id: str) -> tuple[str, bytes] | None:
        with self.connections._lock, self._lock:
            saved = self._rebuilt.get((user_id, connection_id))
            if not self._live(user_id, connection_id) or saved is None:
                return None
            path, media_type, digest = saved
            content = verify_content(self.objects.get(path), digest)
            return (media_type, content) if content is not None else None

    def save_rebuilt(
        self, *, user_id: str, connection_id: str, content: bytes, media_type: str
    ) -> bool:
        from argus.domain.ingestion.documents.config import (
            SOURCE_MAX_BYTES,
            SOURCE_MEDIA_TYPES,
        )

        with self.connections._lock, self._lock:
            raw = self._drafts.get((user_id, connection_id))
            if not self._live(user_id, connection_id) or raw is None:
                return False
            draft = DocumentDraft.model_validate_json(raw)
            if (
                not content
                or len(content) > SOURCE_MAX_BYTES
                or media_type not in SOURCE_MEDIA_TYPES
            ):
                raise ValueError("invalid rebuilt copy")
            path = source_path(user_id=user_id, sha256=draft.sha256, kind="rebuilt")
            digest = hashlib.sha256(content).hexdigest()
            saved = self._rebuilt.get((user_id, connection_id))
            if saved is not None and saved != (path, media_type, digest):
                raise SourceStorageUnavailable("rebuilt_copy_conflict")
            self.objects.put(path, content, media_type)
            self._rebuilt[(user_id, connection_id)] = (path, media_type, digest)
            return True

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
        key = (user_id, draft.connection_id)
        with self.connections._lock, self._lock:
            raw = self._drafts.get(key)
            previous = DocumentDraft.model_validate_json(raw) if raw else None
            if (
                not self._live(user_id, draft.connection_id, holder, draft.updated_at)
                or previous is None
                or previous.version != expected_version
            ):
                return False
            lease = self.connections.get_any_scope(
                user_id=user_id, connection_id=draft.connection_id
            ).lease_until
            if (
                draft.error_code == "document_preparation_interrupted"
                and lease is not None
                and lease > draft.updated_at
            ):
                return False
            job_raw = self._jobs.get(key)
            job = PreparationJob.model_validate_json(job_raw) if job_raw else None
            if unstarted and job is not None and job.draft_version == expected_version:
                return False
            if claim is not None:
                if job is None or job.attempt_id != claim:
                    return False
                self._jobs[key] = job.model_copy(
                    update={"claimed": True}
                ).model_dump_json()
            self._drafts[key] = draft.model_dump_json()
            if read_person_id is not None:
                self._read_people[key] = read_person_id
            return True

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
        with self.connections._lock, self._lock:
            if not self._live(user_id, connection_id, holder, now):
                return False
            key = (user_id, connection_id)
            current = self.pairs.get(key)
            if (current.id if current is not None else None) != pair:
                return False
            if pair is None:
                self._rows.setdefault(key, batch.model_dump_json())
            elif self._pair_rows.get(key, ("",))[0] != pair:
                self._pair_rows[key] = (pair, batch.model_dump_json())
            return True

    def forget(self, *, user_id: str, connection_id: str) -> None:
        with self.connections._lock, self._lock:
            key = (user_id, connection_id)
            paths = {self._sources.get(key)}
            if key in self._rebuilt:
                paths.add(self._rebuilt[key][0])
            remaining = {p for k, p in self._sources.items() if k != key}
            remaining.update(p[0] for k, p in self._rebuilt.items() if k != key)
            for path in paths - remaining - {None}:
                self.objects.remove(path)
            self.objects.delete(
                connection_prefix(user_id=user_id, connection_id=connection_id)
            )
            self._rows.pop(key, None)
            self._drafts.pop(key, None)
            self._sources.pop(key, None)
            self._rebuilt.pop(key, None)
            self._jobs.pop(key, None)
            self._read_people.pop(key, None)

    def owner(self, *, connection_id: str) -> str | None:
        with self.connections._lock, self._lock:
            row = self.connections._rows.get(connection_id)
            if row is None or not self._live(row.user_id, connection_id):
                return None
            return row.user_id if (row.user_id, connection_id) in self._drafts else None

    def job(self, *, user_id: str, connection_id: str) -> PreparationJob | None:
        with self.connections._lock, self._lock:
            raw = (
                self._jobs.get((user_id, connection_id))
                if self._live(user_id, connection_id)
                else None
            )
            return PreparationJob.model_validate_json(raw) if raw is not None else None

    def pending(self, *, now: datetime, limit: int) -> list[tuple[str, str]]:
        from argus.domain.ingestion.documents.jobs import READ_DEADLINE, dispatched

        with self.connections._lock, self._lock:
            rows = []
            for key, raw in self._drafts.items():
                draft = DocumentDraft.model_validate_json(raw)
                stored = self._jobs.get(key)
                job = PreparationJob.model_validate_json(stored) if stored else None
                if (
                    draft.status == "queued"
                    and draft.source_available
                    and dispatched(draft, job)
                    and job.dispatched_at is None
                    and (job.asked_at or draft.updated_at) + READ_DEADLINE > now
                ):
                    continue
                retry = job is not None and job.retry
                if self._live(*key) and (
                    draft.status in {"queued", "preparing"}
                    or (draft.status == "needs_attention" and retry)
                ):
                    rows.append((draft.created_at, key))
            return [key for _, key in sorted(rows)[:limit]]

    def refused_before(
        self, *, before: Mapping[str, datetime]
    ) -> list[tuple[str, str, int]]:
        from argus.domain.owner_scope import space_id

        with self.connections._lock, self._lock:
            rows = []
            for key, raw in self._drafts.items():
                draft = DocumentDraft.model_validate_json(raw)
                lifted = before.get(draft.error_code or "")
                if (
                    draft.status == "saved"
                    and draft.source_available
                    and lifted is not None
                    and draft.updated_at < lifted
                    and self._live(*key)
                    and space_id(
                        self.connections.get_any_scope(
                            user_id=key[0], connection_id=key[1]
                        ).scope
                    )
                    is not None
                ):
                    rows.append((draft.created_at, (*key, draft.version)))
            return [row for _, row in sorted(rows)]

    def pull(self, *, now: datetime, cap: int) -> tuple[str, str] | None:
        with self.connections._lock, self._lock:
            reading: Counter[str] = Counter()
            heads: dict[str, tuple[datetime, tuple[str, str], PreparationJob, datetime]] = {}
            for key, raw in self._drafts.items():
                draft = DocumentDraft.model_validate_json(raw)
                if draft.status not in {"queued", "preparing"} or not self._live(*key):
                    continue
                stored = self._jobs.get(key)
                job = PreparationJob.model_validate_json(stored) if stored else None
                person = self._read_people.get(key, key[0])
                taken = job.dispatched_at if job else None
                lease = self.connections._rows[key[1]].lease_until
                if (lease is not None and lease > now) or (
                    draft.status == "queued"
                    and taken is not None
                    and taken > now - DEFAULT_LEASE
                ):
                    reading[person] += 1
                elif (
                    draft.status == "queued"
                    and draft.source_available
                    and job is not None
                    and taken is None
                    and job.draft_version == draft.version
                    and (job.not_before is None or job.not_before <= now)
                ):
                    head = (draft.created_at, key, job, draft.updated_at)
                    old = heads.get(person)
                    if old is None or (head[0], key[1]) < (old[0], old[1][1]):
                        heads[person] = head
            if sum(reading.values()) >= cap or not heads:
                return None

            def priority(person: str) -> tuple[int, datetime, str]:
                _, _, job, updated = heads[person]
                asked = job.asked_at or updated
                return reading[person], max(
                    asked, job.not_before or asked, self._last_turn.get(person, asked)
                ), person

            person = min(heads, key=priority)
            _, key, job, _ = heads[person]
            last = max(self._last_turn.values(), default=now - timedelta(microseconds=1))
            self._last_turn[person] = max(now, last + timedelta(microseconds=1))
            self._jobs[key] = job.model_copy(
                update={"dispatched_at": now}
            ).model_dump_json()
            return key[1], job.attempt_id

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
        key = (user_id, connection_id)
        with self.connections._lock, self._lock:
            if not self._live(user_id, connection_id) or key not in self._drafts:
                return False
            lease = self.connections.get_any_scope(
                user_id=user_id, connection_id=connection_id
            ).lease_until
            raw = self._jobs.get(key)
            current = PreparationJob.model_validate_json(raw) if raw else None
            previous = DocumentDraft.model_validate_json(self._drafts[key])
            if (
                (lease is not None and lease > now)
                or (current.attempt_id if current else None) != expected_attempt_id
                or (unmarked and current and current.provider_call_started_at)
                or (draft is not None and draft.version != previous.version + 1)
                or (
                    draft is None
                    and job.attempt_id != expected_attempt_id
                    and previous.version != job.draft_version
                )
            ):
                return False
            if draft is not None:
                self._drafts[key] = draft.model_dump_json()
            self._jobs[key] = job.model_dump_json()
            return True

    def mark_provider_call(
        self,
        *,
        user_id: str,
        connection_id: str,
        attempt_id: str,
        holder: str,
        now: datetime,
    ) -> bool:
        key = (user_id, connection_id)
        with self.connections._lock, self._lock:
            raw = self._jobs.get(key)
            job = PreparationJob.model_validate_json(raw) if raw is not None else None
            if (
                not self._live(user_id, connection_id, holder, now)
                or job is None
                or job.attempt_id != attempt_id
            ):
                return False
            row = self.connections._rows[connection_id]
            self.connections._rows[connection_id] = replace(
                row, lease_until=now + call_lease()
            )
            self._jobs[key] = job.model_copy(
                update={
                    "provider_call_started_at": now,
                    "provider_calls": job.provider_calls + 1,
                }
            ).model_dump_json()
            return True
