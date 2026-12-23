"""The retained original and the user-readable copy have separate identities."""

from __future__ import annotations

import hashlib

import pytest
from argus.domain.ingestion.documents.objects import (
    InMemorySourceObjects,
    SourceStorageUnavailable,
    owner_prefix,
    source_path,
)

ORIGINAL = b"sealed receipt fixture"
REBUILT = b"rebuilt receipt fixture"
DIGEST = hashlib.sha256(ORIGINAL).hexdigest()


def test_original_and_rebuilt_have_distinct_deterministic_names() -> None:
    assert source_path(user_id="owner", sha256=DIGEST, kind="sealed") == (
        f"sealed/owner/{DIGEST}"
    )
    assert source_path(user_id="owner", sha256=DIGEST, kind="rebuilt") == (
        f"rebuilt/owner/{DIGEST}"
    )


def test_sealed_retry_is_a_noop_and_changed_bytes_cannot_replace_it() -> None:
    objects = InMemorySourceObjects()
    path = f"sealed/owner/{DIGEST}"
    objects.put(path, ORIGINAL, "image/jpeg")
    objects.put(path, ORIGINAL, "image/jpeg")
    with pytest.raises(SourceStorageUnavailable):
        objects.put(path, b"replacement", "image/jpeg")
    assert objects.get(path) == ORIGINAL
    assert len(objects.objects) == 1


def test_corrupt_original_read_fails_closed() -> None:
    objects = InMemorySourceObjects()
    path = f"sealed/owner/{DIGEST}"
    objects.objects[path] = b"corrupt stored object"
    with pytest.raises(SourceStorageUnavailable):
        objects.get(path)


def test_legacy_original_read_checks_the_content_hash() -> None:
    objects = InMemorySourceObjects()
    path = f"owner/connection/{DIGEST}"
    objects.objects[path] = ORIGINAL
    assert objects.get(path) == ORIGINAL
    objects.objects[path] = b"corrupt legacy object"
    with pytest.raises(SourceStorageUnavailable):
        objects.get(path)


def test_owner_deletion_covers_both_kinds_and_legacy_without_other_owners() -> None:
    objects = InMemorySourceObjects()
    mine = [f"sealed/owner/{DIGEST}", f"rebuilt/owner/{DIGEST}", f"owner/c/{DIGEST}"]
    theirs = f"sealed/other/{DIGEST}"
    for path in [*mine, theirs]:
        objects.objects[path] = ORIGINAL
    objects.delete(owner_prefix("owner"))
    assert objects.objects == {theirs: ORIGINAL}


@pytest.fixture(params=["memory", "postgres"])
def storage_rig(request):
    import os
    from datetime import datetime, timezone
    from uuid import uuid4

    from argus.domain.ingestion.connections import InMemoryConnectionRepository
    from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
    from argus.domain.ingestion.documents.models import DocumentDraft
    from argus.domain.ingestion.documents.store import InMemoryDocumentStore
    from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
    from argus.domain.owner_scope import PERSONAL
    from psycopg_pool import ConnectionPool

    objects = InMemorySourceObjects()
    owner = str(uuid4())
    pool = None
    if request.param == "postgres":
        dsn = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL")
        if not dsn:
            pytest.skip("isolated PostgreSQL is required")
        pool = ConnectionPool(dsn, min_size=0, max_size=4, open=True)
        with pool.connection() as connection:
            connection.execute(
                "insert into auth.users(id,email,is_anonymous) values(%s,%s,false)",
                (owner, f"storage-{owner}@example.test"),
            )
        connections = PostgresConnectionRepository(pool)
        store = PostgresDocumentStore(pool, objects)
    else:
        connections = InMemoryConnectionRepository()
        store = InMemoryDocumentStore(connections, objects)

    def capture(*, write=True, media_type="image/png", content=ORIGINAL):
        now = datetime.now(timezone.utc)
        connection = connections.create(
            user_id=owner,
            source="statement",
            external_ref=str(uuid4()),
            label="receipt",
            now=now,
            scope=PERSONAL,
        )
        draft = DocumentDraft(
            connection_id=connection.id,
            filename="receipt.png",
            media_type=media_type,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            source_available=True,
            created_at=now,
            updated_at=now,
        )
        if write:
            assert store.capture(user_id=owner, draft=draft, content=content)
        return draft

    try:
        yield store, objects, owner, capture, pool
    finally:
        if pool:
            with pool.connection() as connection:
                connection.execute("delete from auth.users where id=%s", (owner,))
            pool.close()


def test_store_keeps_original_internal_until_rebuilt_is_written(storage_rig) -> None:
    store, objects, owner, capture, _ = storage_rig
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert store.source(**key) == ORIGINAL
    assert store.rebuilt(**key) is None
    assert store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    assert store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    assert store.rebuilt(**key) == ("image/jpeg", REBUILT)
    assert store.source(**key) == ORIGINAL
    assert set(objects.objects) == {
        f"sealed/{owner}/{DIGEST}",
        f"rebuilt/{owner}/{DIGEST}",
    }


def test_rebuilt_conflict_and_corruption_fail_closed(storage_rig) -> None:
    store, objects, owner, capture, _ = storage_rig
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    with pytest.raises(SourceStorageUnavailable):
        store.save_rebuilt(**key, content=ORIGINAL, media_type="image/jpeg")
    objects.objects[f"rebuilt/{owner}/{DIGEST}"] = ORIGINAL
    with pytest.raises(SourceStorageUnavailable):
        store.rebuilt(**key)


def test_disconnect_preserves_shared_copies_until_last_reference(storage_rig) -> None:
    store, objects, owner, capture, _ = storage_rig
    first, second = capture(), capture()
    for draft in (first, second):
        store.save_rebuilt(
            user_id=owner,
            connection_id=draft.connection_id,
            content=REBUILT,
            media_type="image/jpeg",
        )
    store.forget(user_id=owner, connection_id=first.connection_id)
    assert store.source(user_id=owner, connection_id=second.connection_id) == ORIGINAL
    assert store.rebuilt(user_id=owner, connection_id=second.connection_id) == (
        "image/jpeg",
        REBUILT,
    )
    store.forget(user_id=owner, connection_id=second.connection_id)
    assert not objects.objects
    assert not store.save_rebuilt(
        user_id=owner,
        connection_id=second.connection_id,
        content=REBUILT,
        media_type="image/jpeg",
    )


def test_copy_erasure_failure_keeps_reference_for_retry(storage_rig, monkeypatch) -> None:
    store, objects, owner, capture, _ = storage_rig
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    remove = objects.remove
    with monkeypatch.context() as patch:

        def fail(path):
            raise SourceStorageUnavailable("temporary")

        patch.setattr(objects, "remove", fail)
        with pytest.raises(SourceStorageUnavailable):
            store.forget(**key)
    assert store.draft(**key) is not None
    assert objects.remove == remove
    store.forget(**key)
    assert store.draft(**key) is None
    assert not objects.objects


def test_other_owner_cannot_read_or_publish_copy(storage_rig) -> None:
    from uuid import uuid4

    store, _, owner, capture, _ = storage_rig
    draft = capture()
    store.save_rebuilt(
        user_id=owner,
        connection_id=draft.connection_id,
        content=REBUILT,
        media_type="image/jpeg",
    )
    key = dict(user_id=str(uuid4()), connection_id=draft.connection_id)
    assert store.source(**key) is None
    assert store.rebuilt(**key) is None
    assert not store.save_rebuilt(**key, content=ORIGINAL, media_type="image/jpeg")


def test_postgres_copy_constraints_reject_owner_and_partial_references(
    storage_rig,
) -> None:
    import psycopg

    store, _, owner, capture, pool = storage_rig
    if pool is None:
        pytest.skip("database constraints")
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    for statement in (
        "update public.financial_document_extractions set rebuilt_path='sealed/forbidden' where connection_id=%s",
        "update public.financial_document_extractions set rebuilt_sha256=null where connection_id=%s",
        "update public.financial_document_extractions set source_path=rebuilt_path where connection_id=%s",
    ):
        with (
            pytest.raises(psycopg.errors.CheckViolation),
            pool.connection() as connection,
        ):
            connection.execute(statement, (draft.connection_id,))
    with pool.connection() as connection:
        assert connection.execute(
            "select source_path,rebuilt_path,source_bytes is null from public.financial_document_extractions where connection_id=%s",
            (draft.connection_id,),
        ).fetchone() == (f"sealed/{owner}/{DIGEST}", f"rebuilt/{owner}/{DIGEST}", True)


def test_storage_adapter_never_upserts_and_verifies_duplicate_bytes() -> None:
    from argus.domain.ingestion.documents.objects import SupabaseSourceObjects
    from storage3.exceptions import StorageApiError

    class Bucket:
        def __init__(self):
            self.saved = {}
            self.options = []

        def upload(self, path, content, options):
            self.options.append(options)
            if path in self.saved:
                raise StorageApiError("exists", "Duplicate", 409)
            self.saved[path] = content

        def download(self, path):
            return self.saved[path]

    class Storage:
        def from_(self, name):
            return bucket

    bucket = Bucket()
    objects = SupabaseSourceObjects(Storage())
    path = f"sealed/owner/{DIGEST}"
    objects.put(path, ORIGINAL, "image/jpeg")
    objects.put(path, ORIGINAL, "image/jpeg")
    assert all(options["upsert"] == "false" for options in bucket.options)
    bucket.saved[path] = b"corruption"
    with pytest.raises(SourceStorageUnavailable):
        objects.put(path, ORIGINAL, "image/jpeg")
    assert bucket.saved[path] == b"corruption"


def test_postgres_crash_intent_is_not_extracted_and_disconnect_erases_it(
    storage_rig, monkeypatch
) -> None:
    store, objects, owner, capture, pool = storage_rig
    if pool is None:
        pytest.skip("durable crash checkpoint requires PostgreSQL")
    draft = capture(write=False).model_copy(update={"status": "queued", "consent": True})
    put = objects.put

    def crash(path, content, media_type):
        put(path, content, media_type)
        raise SystemExit("crashed after upload")

    with monkeypatch.context() as patch:
        patch.setattr(objects, "put", crash)
        with pytest.raises(SystemExit):
            store.capture(user_id=owner, draft=draft, content=ORIGINAL)
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert not store.draft(**key).source_available
    assert store.source(**key) is None
    from unittest.mock import Mock

    from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
    from argus.domain.ingestion.documents.jobs import DISPATCH_WINDOW, PreparationJobs
    from argus.domain.ingestion.documents.service import DocumentsService
    from argus.domain.ingestion.hub import IngestionHub

    now = draft.updated_at + DISPATCH_WINDOW
    hub = IngestionHub(
        PostgresConnectionRepository(pool), box=None, sink=Mock(), clock=lambda: now
    )
    service = DocumentsService(hub, store, Mock())
    assert store.pull(now=now, cap=3) is None
    assert (owner, draft.connection_id) in store.pending(now=now, limit=100)
    assert PreparationJobs(service).sweep().errors == 0
    settled = store.draft(**key)
    assert (settled.status, settled.error_code) == (
        "needs_attention",
        "document_source_unavailable",
    )
    assert store.pull(now=now, cap=3) is None
    assert f"sealed/{owner}/{DIGEST}" in objects.objects
    store.forget(**key)
    assert not objects.objects
    assert store.draft(**key) is None


@pytest.mark.parametrize("media_type", ["image/png", "application/pdf"])
def test_postgres_legacy_inline_bytes_are_verified_and_selected_by_format(storage_rig, media_type) -> None:
    store, _, owner, capture, pool = storage_rig
    if pool is None:
        pytest.skip("legacy inline storage is PostgreSQL only")
    from psycopg.types.json import Jsonb

    draft = capture(write=False, media_type=media_type)
    with pool.connection() as connection:
        connection.execute(
            "insert into public.financial_document_extractions(connection_id,user_id,draft,source_bytes) values(%s,%s,%s,%s)",
            (draft.connection_id, owner, Jsonb(draft.model_dump(mode="json")), ORIGINAL),
        )
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert store.source(**key) == ORIGINAL
    assert store.rebuilt(**key) is None
    assert store.download_source(**key) == ((media_type, ORIGINAL) if media_type == "application/pdf" else None)
    with pool.connection() as connection:
        connection.execute(
            "update public.financial_document_extractions set source_bytes=%s where connection_id=%s",
            (b"tampered", draft.connection_id),
        )
    with pytest.raises(SourceStorageUnavailable):
        store.source(**key)
    store.forget(**key)
    with pool.connection() as connection:
        assert connection.execute(
            "select count(*) from public.financial_document_extractions where connection_id=%s",
            (draft.connection_id,),
        ).fetchone() == (0,)


def test_capture_rejects_bytes_that_do_not_match_the_intake_digest(storage_rig):
    store, objects, owner, capture, _ = storage_rig
    draft = capture(write=False)
    with pytest.raises(SourceStorageUnavailable):
        store.capture(user_id=owner, draft=draft, content=b"different original")
    assert not objects.objects
    assert store.source(user_id=owner, connection_id=draft.connection_id) is None


def test_unchanged_account_deletion_caller_removes_every_owner_prefix():
    from unittest.mock import Mock

    from argus.domain.account_deletion.service import AccountDeletionService

    objects = InMemorySourceObjects()
    mine = [f"sealed/owner/{DIGEST}", f"rebuilt/owner/{DIGEST}", f"owner/c/{DIGEST}"]
    theirs = f"rebuilt/other/{DIGEST}"
    for path in [*mine, theirs]:
        objects.objects[path] = ORIGINAL
    service = object.__new__(AccountDeletionService)
    service._sources = objects
    service._profile_images = None
    service._record_step = Mock()
    service._renew = Mock()
    service._business = Mock()
    run = {"id": "run", "claim": "claim", "steps": {}}
    assert service._erase_sources("owner", "subject", run) is None
    assert objects.objects == {theirs: ORIGINAL}
    service._renew.assert_called_once_with(run["id"], run["claim"])
    service._business.require_detached.assert_called_once_with("owner")
    service._record_step.assert_called_once_with("subject", "storage", "deleted", run=run)


@pytest.mark.parametrize(
    "media_type",
    [
        "application/pdf",
        "text/plain",
        "text/csv",
        "message/rfc822",
        "application/xml",
        "text/xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ],
)
def test_non_image_download_preserves_verified_original(storage_rig, media_type):
    store, objects, owner, capture, _ = storage_rig
    draft = capture(media_type=media_type)
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert store.download_source(**key) == (media_type, ORIGINAL)
    assert store.rebuilt(**key) is None
    assert list(objects.objects) == [f"sealed/{owner}/{DIGEST}"]
    objects.objects[f"sealed/{owner}/{DIGEST}"] = b"corrupted"
    with pytest.raises(SourceStorageUnavailable):
        store.download_source(**key)


def test_image_download_never_falls_back_to_original(storage_rig):
    store, _, owner, capture, _ = storage_rig
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert store.source(**key) == ORIGINAL
    assert store.download_source(**key) is None
    assert store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    assert store.download_source(**key) == ("image/jpeg", REBUILT)
    assert store.source(**key) == ORIGINAL


@pytest.fixture
def rebuilds(monkeypatch):
    """The media type of every image this process started to rebuild."""
    from argus.domain.ingestion.documents import rebuilt

    started, produce = [], rebuilt.rebuild_image

    def counted(content, media_type):
        started.append(media_type)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", counted)
    return started


def receipt_png() -> bytes:
    from pathlib import Path

    fixtures = Path(__file__).parents[1] / "document_extraction_fixtures"
    return (fixtures / "receipt-dop.png").read_bytes()


def connections(store):
    from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
    from argus.domain.ingestion.documents.store import InMemoryDocumentStore

    if isinstance(store, InMemoryDocumentStore):
        return store.connections
    return PostgresConnectionRepository(store._pool)


def test_concurrent_first_image_downloads_share_one_rebuild(
    storage_rig, rebuilds, monkeypatch
):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from argus.domain.ingestion.documents import rebuilt

    store, objects, owner, capture, _ = storage_rig
    content = receipt_png()
    draft = capture(content=content)
    key = dict(user_id=owner, connection_id=draft.connection_id)
    together, counted = Barrier(3), rebuilt.rebuild_image

    def slow(content, media_type):
        copy = counted(content, media_type)
        time.sleep(0.2)
        return copy

    monkeypatch.setattr(rebuilt, "rebuild_image", slow)

    def download(_attempt):
        together.wait(timeout=5)
        return rebuilt.ensure_rebuilt_image(store=store, **key)

    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(download, range(3)))
    assert rebuilds == ["image/png"]
    assert len(set(results)) == 1
    assert results[0] == store.download_source(**key)
    assert results[0][0] == "image/jpeg"
    assert results[0][1].startswith(b"\xff\xd8") and results[0][1] != content
    assert store.source(**key) == content
    assert len(objects.objects) == 2


def test_an_image_that_cannot_be_rebuilt_keeps_the_verdict_of_a_read(
    storage_rig, rebuilds
):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError
    from argus.domain.owner_scope import PERSONAL

    store, objects, owner, capture, _ = storage_rig
    draft = capture(content=b"not an image")
    key = dict(user_id=owner, connection_id=draft.connection_id)
    for _ in range(3):
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            rebuilt.ensure_rebuilt_image(store=store, **key)
    assert len(rebuilds) == 1
    kept = store.draft(**key)
    assert (kept.status, kept.error_code) == ("needs_attention", "invalid_document")
    assert kept.version == draft.version + 1
    assert store.source(**key) == b"not an image"
    assert len(objects.objects) == 1
    connection = connections(store).get(**key, scope=PERSONAL)
    assert (connection.status, connection.last_error_code) == ("error", "invalid_document")
    assert connection.lease_until is None


def test_an_image_that_uses_all_its_cpu_time_is_judged_once(
    storage_rig, rebuilds, monkeypatch
):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=receipt_png())
    key = dict(user_id=owner, connection_id=draft.connection_id)
    # What the kernel sends a child at its CPU limit.
    monkeypatch.setattr(
        rebuilt,
        "_IMAGE_REBUILD",
        "import os, signal; os.kill(os.getpid(), signal.SIGXCPU)",
    )
    for _ in range(2):
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            rebuilt.ensure_rebuilt_image(store=store, **key)
    assert len(rebuilds) == 1
    kept = store.draft(**key)
    assert (kept.status, kept.error_code) == ("needs_attention", "invalid_document")


@pytest.mark.parametrize(
    "code", ["document_preparation_interrupted", "document_preparation_timeout"]
)
def test_a_file_whose_read_failed_for_now_is_judged_once(storage_rig, rebuilds, code):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=b"not an image")
    key = dict(user_id=owner, connection_id=draft.connection_id)
    failed = draft.model_copy(
        update={
            "status": "needs_attention",
            "error_code": code,
            "version": draft.version + 1,
        }
    )
    assert store.update(user_id=owner, draft=failed, expected_version=draft.version)
    for _ in range(2):
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            rebuilt.ensure_rebuilt_image(store=store, **key)
    assert len(rebuilds) == 1
    assert store.draft(**key).error_code == "invalid_document"


def test_the_verdict_on_a_file_a_read_holds_is_that_reads(storage_rig):
    from datetime import datetime, timezone

    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError
    from argus.domain.owner_scope import PERSONAL

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=b"not an image")
    key = dict(user_id=owner, connection_id=draft.connection_id)
    held = dict(connection_id=draft.connection_id, holder="reader")
    assert connections(store).lease(**held, now=datetime.now(timezone.utc))
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        rebuilt.ensure_rebuilt_image(store=store, **key)
    assert store.draft(**key) == draft
    assert connections(store).get(**key, scope=PERSONAL).lease_holder == "reader"


def test_a_server_fault_is_never_kept_as_the_images_verdict(storage_rig, monkeypatch):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=receipt_png())
    key = dict(user_id=owner, connection_id=draft.connection_id)
    read_by_the_parent = DocumentExtractionError("document_memory_limit")
    read_by_the_parent.metadata["rejection_path"] = "parent_memory_check"
    faults = [
        ("subprocess.Popen", OSError(12, "no process"), "document_preparation_interrupted"),
        ("_RESOURCE_WRAPPER", "raise SystemExit(1)", "document_preparation_interrupted"),
        (
            "_IMAGE_REBUILD",
            "import sys; sys.exit(14)",
            "document_preparation_interrupted",
        ),
        ("rebuild_image", read_by_the_parent, "document_memory_limit"),
        (
            "_RESOURCE_WRAPPER",
            "import os, signal; os.kill(os.getpid(), signal.SIGKILL)",
            "document_preparation_interrupted",
        ),
        # This server ran out of time: it says nothing about the file.
        ("IMAGE_WALL_SECONDS", 0, "document_preparation_timeout"),
    ]
    for name, fault, code in faults:
        with monkeypatch.context() as patch:
            if isinstance(fault, Exception):

                def fails(*_args, fault=fault, **_kwargs):
                    raise fault

                fault = fails
            patch.setattr(f"{rebuilt.__name__}.{name}", fault)
            with pytest.raises(DocumentExtractionError, match=code):
                rebuilt.ensure_rebuilt_image(store=store, **key)
        assert store.draft(**key) == draft
    assert rebuilt.ensure_rebuilt_image(store=store, **key)[0] == "image/jpeg"


@pytest.mark.parametrize("status", ["queued", "preparing", "review_ready", "dismissed"])
def test_a_failed_preview_leaves_the_state_of_a_read_alone(storage_rig, status):
    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=b"not an image")
    key = dict(user_id=owner, connection_id=draft.connection_id)
    settled = draft.model_copy(update={"status": status, "version": draft.version + 1})
    assert store.update(user_id=owner, draft=settled, expected_version=draft.version)
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        rebuilt.ensure_rebuilt_image(store=store, **key)
    assert store.draft(**key) == settled


def test_a_failed_preview_leaves_what_a_finished_read_found(storage_rig):
    from datetime import datetime, timezone

    from argus.domain.ingestion.documents import rebuilt
    from argus.domain.ingestion.documents.models import (
        DocumentExtractionError,
        ExtractionBatch,
    )

    store, _, owner, capture, _ = storage_rig
    draft = capture(content=b"not an image")
    key = dict(user_id=owner, connection_id=draft.connection_id)
    held = dict(
        connection_id=draft.connection_id, holder="reader", now=datetime.now(timezone.utc)
    )
    assert connections(store).lease(**held)
    assert store.save(user_id=owner, **held, batch=ExtractionBatch(candidates=()))
    connections(store).release(connection_id=draft.connection_id, holder="reader")
    found = draft.model_copy(
        update={
            "status": "needs_attention",
            "error_code": "unreadable_document",
            "version": draft.version + 1,
        }
    )
    assert store.update(user_id=owner, draft=found, expected_version=draft.version)
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        rebuilt.ensure_rebuilt_image(store=store, **key)
    assert store.draft(**key) == found


def test_a_stored_copy_is_served_whatever_the_read_said(storage_rig, rebuilds):
    from argus.domain.ingestion.documents import rebuilt

    store, _, owner, capture, _ = storage_rig
    draft = capture()
    key = dict(user_id=owner, connection_id=draft.connection_id)
    assert store.save_rebuilt(**key, content=REBUILT, media_type="image/jpeg")
    refused = draft.model_copy(
        update={
            "status": "needs_attention",
            "error_code": "document_too_large",
            "version": draft.version + 1,
        }
    )
    assert store.update(user_id=owner, draft=refused, expected_version=draft.version)
    assert rebuilt.ensure_rebuilt_image(store=store, **key) == ("image/jpeg", REBUILT)
    assert not rebuilds
