"""Day-30 purge through the existing sweep with synthetic PostgreSQL and bytes."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from argus.domain import resend_email
from argus.domain.business.contracts.actions import (
    ApproveExpense,
    ApproveIncome,
    ProposeActivity,
)
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.custody_graph import PostgresBusinessCustodyGraph
from argus.domain.business.purge import (
    MONEY_TABLES,
    BusinessPurgePending,
    PostgresBusinessPurge,
)
from argus.domain.resend_email import SMTP_PASSWORD_ENV
from loguru import logger

from tests import test_business_account_deletion_postgres as deletion
from tests import test_business_custody_graph_postgres as graph
from tests.business_accept_support import seen_gaps
from tests.business_cleanup import delete_spaces

users = graph.users
actions = graph.actions
prepared = graph.prepared
custody = graph.custody
pytestmark = [graph.pytestmark, pytest.mark.owner_acts]
#: What a sweep reports when it finds nothing to do.
IDLE = dict(
    resumed=0,
    done=0,
    pending=0,
    failed=0,
    busy=0,
    mail_sent=0,
    mail_failed=0,
)


@pytest.fixture(autouse=True)
def cleanup_purge_receipt(custody):
    yield
    with custody["pool"].connection() as db:
        db.execute(
            "delete from argus_private.business_purge_runs where space_id=%s",
            (custody["space"],),
        )


def expiry(w, *, days=30):
    with w["pool"].connection() as db:
        db.execute(
            "update public.spaces set closed_at=clock_timestamp()-%s where id=%s",
            (timedelta(days=days), w["space"]),
        )


def remover(w, monkeypatch):
    def remove(path):
        w["objects"].rows.pop(path, None)

    monkeypatch.setattr(w["objects"], "remove", remove, raising=False)
    return remove


def _no_account_record(w, kind):
    """One approved record with no account and no funding, its activity id."""

    service, context = w["service"], w["context"]
    evidence = graph.actions_fixture.source(service, context, f"Documento {kind}")
    key, lease = graph.actions_fixture.prepare(
        service,
        context,
        [
            ProposeActivity(
                facts=BusinessFactPatch.model_validate(
                    {
                        name: {"state": "known", "value": value}
                        for name, value in {
                            "kind": kind,
                            "amount": "500",
                            "currency": "DOP",
                            "occurred_on": "2026-10-09",
                        }.items()
                    }
                ),
                source_ids=(evidence,),
            )
        ],
    )
    draft = service.execute(context, key, 0, lease=lease)
    gaps = seen_gaps(service, context, draft.draft_id)
    approve, request = (
        (
            service.approve,
            ApproveExpense(
                version=draft.version, action="record_expense", accept_gaps=gaps
            ),
        )
        if kind == "expense"
        else (
            service.approve_income,
            ApproveIncome(
                version=draft.version, action="record_income", accept_gaps=gaps
            ),
        )
    )
    return str(approve(context, draft.draft_id, request, str(uuid4())).activity_id)


@pytest.mark.parametrize("owner_deleted", [False, True])
def test_sweep_purges_records_with_no_account(custody, monkeypatch, owner_deleted):
    w = custody
    remover(w, monkeypatch)
    activities = [_no_account_record(w, kind) for kind in ("expense", "income")]
    deletion.close(w)
    if owner_deleted:
        assert deletion.command(w).delete_account(user_id=w["old"]).status == "done"
    with w["pool"].connection() as db:
        scope = PostgresBusinessCustodyGraph._scope(db, w["space"], w["old"], lock=False)
    assert set(activities) <= set(scope["activities"])
    expiry(w)
    assert deletion.command(w).resume_pending(idle_seconds=0)["done"] == 1
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select count(*) from public.financial_activity_groups where id=any(%s::uuid[])",
                (activities,),
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "select count(*) from public.financial_records where owner_space_id=%s",
                (w["space"],),
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("owner_deleted", [False, True])
def test_existing_sweep_purges_complete_expired_graph_and_originals(
    custody, monkeypatch, owner_deleted
):
    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    if owner_deleted:
        assert deletion.command(w).delete_account(user_id=w["old"]).status == "done"
    with w["pool"].connection() as db:
        scope = PostgresBusinessCustodyGraph._scope(db, w["space"], w["old"], lock=False)
    expiry(w)
    outcome = deletion.command(w).resume_pending(idle_seconds=0)
    assert outcome == {**IDLE, **dict(resumed=1, done=1)}
    assert not w["objects"].rows
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select 1 from public.spaces where id=%s", (w["space"],)
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "select 1 from public.financial_activity_groups where id=any(%s::uuid[])",
                (scope["activities"],),
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "select 1 from public.financial_accounts where id=any(%s::uuid[])",
                (scope["accounts"],),
            ).fetchone()
            is None
        )
        # The restrict rule holds these rows back from the space cascade; the
        # purge deletes every one of them itself.
        for table, column in MONEY_TABLES:
            assert (
                db.execute(
                    f"select 1 from public.{table} where {column}=%s", (w["space"],)
                ).fetchone()
                is None
            ), table
        assert (
            db.execute(
                "select 1 from public.financial_document_extractions where connection_id=%s",
                (w["cid"],),
            ).fetchone()
            is None
        )
        for table in (
            "business_custody_moves",
            "business_custody_reservations",
            "business_custody_objects",
            "business_departure_aliases",
        ):
            assert (
                db.execute(
                    f"select 1 from argus_private.{table} where space_id=%s",
                    (w["space"],),
                ).fetchone()
                is None
            )
        receipt = db.execute(
            "select status,placeholder_id,claim_id,completed_at from argus_private.business_purge_runs where space_id=%s",
            (w["space"],),
        ).fetchone()
        assert receipt[:3] == ("done", None, None) and receipt[3] is not None
        assert (
            db.execute(
                "select count(*) from argus_private.business_purge_objects"
            ).fetchone()[0]
            == 0
        )
        # A Business can expire while its members still receive replies elsewhere.
        for table, key, value in (
            ("whatsapp_sender_links", "id", w["transport"]["link"]),
            ("whatsapp_reply_attempts", "link_id", w["transport"]["link"]),
            ("whatsapp_reply_groups", "link_id", w["transport"]["link"]),
            ("whatsapp_reply_days", "sender_hash", w["transport"]["sender"]),
        ):
            assert db.execute(
                f"select count(*) from public.{table} where {key}=%s", (value,)
            ).fetchone()[0] == (0 if owner_deleted else 1)
    assert deletion.Auth().user_exists(w["old"]) is not owner_deleted
    assert deletion.command(w).resume_pending(idle_seconds=0)["resumed"] == 0


def test_failed_object_delete_retains_retry_plan_and_sweep_finishes(custody, monkeypatch):
    w = custody
    remove = remover(w, monkeypatch)
    deletion.close(w)
    assert deletion.command(w).delete_account(user_id=w["old"]).status == "done"
    expiry(w)
    monkeypatch.setattr(
        w["objects"],
        "remove",
        lambda path: (_ for _ in ()).throw(RuntimeError("storage unavailable")),
    )
    service = deletion.command(w)
    assert service.resume_pending(idle_seconds=0)["pending"] == 1
    with w["pool"].connection() as db:
        assert db.execute(
            "select status,claim_id from argus_private.business_purge_runs where space_id=%s",
            (w["space"],),
        ).fetchone() == ("data_deleted", None)
        assert (
            db.execute(
                "select count(*) from argus_private.business_purge_objects where deleted_at is null"
            ).fetchone()[0]
            == 2
        )
    assert len(w["objects"].rows) == 2
    monkeypatch.setattr(w["objects"], "remove", remove)
    assert service.resume_pending(idle_seconds=0)["done"] == 1
    assert w["objects"].rows == {}


def test_the_worker_pass_purges_at_day_thirty_and_retries_the_erasure_a_day_later(
    custody, monkeypatch
):
    from workflows.document_worker import purges

    w = custody
    remove = remover(w, monkeypatch)
    deletion.close(w)
    clock = [datetime.now(timezone.utc)]
    daily = purges(
        w["pool"],
        w["objects"],
        lambda: deletion.command(w),
        every=timedelta(days=1),
        clock=lambda: clock[0],
    )

    def run_status():
        with w["pool"].connection() as db:
            row = db.execute(
                "select status from argus_private.business_purge_runs where space_id=%s",
                (w["space"],),
            ).fetchone()
        return row and row[0]

    expiry(w, days=29)
    before = graph._snapshot(w)
    daily.tick()
    assert graph._snapshot(w) == before and run_status() is None

    expiry(w)
    due = graph._snapshot(w)
    daily.tick()
    assert graph._snapshot(w) == due, "the pass already ran today"

    monkeypatch.setattr(
        w["objects"],
        "remove",
        lambda path: (_ for _ in ()).throw(RuntimeError("storage unavailable")),
    )
    clock[0] += timedelta(days=1)
    daily.tick()
    assert run_status() == "data_deleted" and len(w["objects"].rows) == 2

    monkeypatch.setattr(w["objects"], "remove", remove)
    daily.tick()
    assert len(w["objects"].rows) == 2, "the retry waits for the next day's pass"
    clock[0] += timedelta(days=1)
    daily.tick()
    assert run_status() == "done" and w["objects"].rows == {}


@pytest.mark.parametrize("missing", ["CUADRAO_APP_ORIGIN", SMTP_PASSWORD_ENV])
def test_a_reminder_that_cannot_be_sent_is_logged_and_counted_and_day_thirty_still_purges(
    custody, monkeypatch, missing
):
    from workflows.document_worker import purges

    w = custody
    remover(w, monkeypatch)
    monkeypatch.setattr(
        resend_email.smtplib,
        "SMTP_SSL",
        lambda *a, **k: pytest.fail("no mail can go out with a setting missing"),
    )
    monkeypatch.setenv(SMTP_PASSWORD_ENV, "synthetic-only")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.delenv("ARGUS_APP_ORIGIN", raising=False)
    monkeypatch.delenv(missing)
    with w["pool"].connection() as db:
        db.execute(
            "update auth.users set email_confirmed_at=now() where id=%s", (w["old"],)
        )
    deletion.close(w)
    with w["pool"].connection() as db:
        # Only the reminder waits: the close's own notices are not this test's.
        db.execute(
            "delete from public.business_close_mail_outbox where space_id=%s",
            (w["space"],),
        )
    clock = [datetime.now(timezone.utc)]
    daily = purges(
        w["pool"],
        w["objects"],
        lambda: deletion.command(w),
        every=timedelta(days=1),
        clock=lambda: clock[0],
    )
    records = []
    sink = logger.add(lambda message: records.append(message.record), level="INFO")
    try:
        expiry(w, days=24)
        daily.tick()
        reminder_day = list(records)
        records.clear()
        expiry(w)
        clock[0] += timedelta(days=1)
        daily.tick()
    finally:
        logger.remove(sink)

    unsent = [r for r in reminder_day if r["message"].startswith("Close mail not sent")]
    assert [(r["level"].name, r["extra"]["setting"]) for r in unsent] == [
        ("ERROR", missing)
    ]
    assert "synthetic-only" not in str(reminder_day)
    (passed,) = [r for r in reminder_day if r["message"].startswith("Purge pass")]
    assert "'mail_sent': 0, 'mail_failed': 1" in passed["message"]
    with w["pool"].connection() as db:
        assert db.execute(
            "select status from argus_private.business_purge_runs where space_id=%s",
            (w["space"],),
        ).fetchone() == ("done",)
        assert not db.execute(
            "select 1 from public.spaces where id=%s", (w["space"],)
        ).fetchone()
    (passed,) = [r for r in records if r["message"].startswith("Purge pass")]
    assert "'done': 1" in passed["message"]


def test_before_deadline_and_active_business_are_untouched(custody, monkeypatch):
    w = custody
    remover(w, monkeypatch)
    assert deletion.command(w).resume_pending(idle_seconds=0)["resumed"] == 0
    deletion.close(w)
    expiry(w, days=29)
    before = graph._snapshot(w)
    assert deletion.command(w).resume_pending(idle_seconds=0)["resumed"] == 0
    assert graph._snapshot(w) == before and len(w["objects"].rows) == 2


def test_shared_original_and_other_business_survive_one_business_purge(
    custody, monkeypatch
):
    from tests.test_business_spaces_migration_postgres import connection, space

    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    with w["pool"].connection() as db:
        other_space = space(db, w["old"])
        other_connection = connection(db, w["old"], other_space)
        db.execute(
            "insert into public.financial_document_extractions(connection_id,user_id,draft,source_bucket,source_path,source_sha256,source_size_bytes,source_media_type) select %s,user_id,jsonb_set(draft,'{connection_id}',to_jsonb(%s::text)),source_bucket,source_path,source_sha256,source_size_bytes,source_media_type from public.financial_document_extractions where connection_id=%s",
            (other_connection, other_connection, w["cid"]),
        )
        saved = db.execute(
            "select to_jsonb(s) from public.spaces s where id=%s", (other_space,)
        ).fetchone()[0]
        source = db.execute(
            "select source_path from public.financial_document_extractions where connection_id=%s",
            (other_connection,),
        ).fetchone()[0]
    expiry(w)
    assert deletion.command(w).resume_pending(idle_seconds=0)["done"] == 1
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select to_jsonb(s) from public.spaces s where id=%s", (other_space,)
            ).fetchone()[0]
            == saved
        )
        assert db.execute(
            "select source_path from public.financial_document_extractions where connection_id=%s",
            (other_connection,),
        ).fetchone() == (source,)
    assert source in w["objects"].rows


def test_unverified_storage_delete_does_not_settle(custody, monkeypatch):
    w = custody
    monkeypatch.setattr(w["objects"], "remove", lambda path: None, raising=False)
    deletion.close(w)
    expiry(w)
    with pytest.raises(BusinessPurgePending):
        PostgresBusinessPurge(w["pool"], w["objects"], deletion.Auth()).purge(
            space_id=w["space"]
        )


def test_service_role_cannot_create_or_claim_purge(custody):
    import psycopg

    w = custody
    with w["pool"].connection() as db, db.transaction():
        db.execute("set local role service_role")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "insert into argus_private.business_purge_runs(space_id,closed_at) values(%s,now()-interval '30 days')",
                (str(uuid4()),),
            )


def test_failed_graph_validation_keeps_records_and_retry_converges(custody, monkeypatch):
    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    with w["pool"].connection() as db:
        account = db.execute(
            "insert into public.financial_accounts(user_id,type,currency) values(%s,'cash','DOP') returning id",
            (w["old"],),
        ).fetchone()[0]
        record = db.execute(
            "insert into public.financial_records(user_id,account_id,record_kind) values(%s,%s,'expense') returning id",
            (w["old"], account),
        ).fetchone()[0]
        db.execute(
            "insert into public.financial_record_revisions(record_id,user_id,revision,amount_minor,as_of,as_of_zone) values(%s,%s,1,100,now(),'UTC')",
            (record, w["old"]),
        )
        group = db.execute(
            "select id from public.financial_activity_groups where user_id=%s limit 1",
            (w["old"],),
        ).fetchone()[0]
        db.execute(
            "insert into public.financial_activity_memberships(activity_id,user_id,activity_revision,record_id,record_revision,record_owner_id,role) values(%s,%s,1,%s,1,%s,'destination')",
            (group, w["old"], record, w["old"]),
        )
    expiry(w)
    before = graph._snapshot(w)
    purge = PostgresBusinessPurge(w["pool"], w["objects"], deletion.Auth())
    with pytest.raises(RuntimeError, match="cross_scope"):
        purge.purge(space_id=w["space"])
    assert graph._snapshot(w) == before and not w["objects"].erased
    with w["pool"].connection() as db:
        db.execute(
            "delete from public.financial_activity_memberships where record_id=%s",
            (record,),
        )
    purge.purge(space_id=w["space"])
    with w["pool"].connection() as db:
        assert db.execute(
            "select 1 from public.financial_records where id=%s", (record,)
        ).fetchone() == (1,)


def test_two_sweeps_do_not_run_the_same_storage_plan_together(custody, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    w = custody
    remove = remover(w, monkeypatch)
    deletion.close(w)
    expiry(w)
    entered, release = Event(), Event()

    def blocked_remove(path):
        entered.set()
        assert release.wait(5)
        remove(path)

    monkeypatch.setattr(w["objects"], "remove", blocked_remove)
    purge = PostgresBusinessPurge(w["pool"], w["objects"], deletion.Auth())
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(purge.sweep)
        try:
            assert entered.wait(5)
            assert purge.sweep() == {**IDLE, **dict(busy=1)}
        finally:
            release.set()
        assert first.result(timeout=10)["done"] == 1


class LogoObjects:
    """Synthetic picture storage that records which space rows existed at
    each erase, and can be made to fail."""

    def __init__(self, pool, paths):
        self.pool, self.rows, self.erased, self.fail = (
            pool,
            dict.fromkeys(paths, b"webp"),
            [],
            False,
        )

    def put(self, path, content, media_type):
        self.rows[path] = content

    def files(self, folder):
        return [
            path
            for path in self.rows
            if path.startswith(folder) and "/" not in path[len(folder) :]
        ]

    def remove(self, path):
        if self.fail:
            raise OSError("synthetic picture storage outage")
        space_id = path.split("/")[1]
        with self.pool.connection() as db:
            row = db.execute(
                "select exists(select 1 from public.spaces where id=%s),"
                " exists(select 1 from public.business_logos where space_id=%s)",
                (space_id, space_id),
            ).fetchone()
        self.erased.append((path, row))
        self.rows.pop(path, None)

    def signed_urls(self, paths, expires_in):
        return {}

    def remove_identity(self, space_id):
        for path in list(self.rows):
            if path.startswith(f"business/{space_id}/identity/"):
                self.remove(path)


def test_workspace_asset_blocks_purge_without_picture_storage(custody, monkeypatch):
    w = custody
    remover(w, monkeypatch)
    with w["pool"].connection() as db:
        db.execute(
            "insert into argus_private.business_workspace_assets(space_id,sha256,width,height) values(%s,%s,64,64)",
            (w["space"], "a" * 64),
        )
    deletion.close(w)
    expiry(w)
    before = graph._snapshot(w)
    outcome = deletion.command(w).resume_pending(idle_seconds=0)
    assert outcome["pending"] == 1
    assert graph._snapshot(w) == before
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select count(*) from argus_private.business_workspace_assets where space_id=%s",
                (w["space"],),
            ).fetchone()[0]
            == 1
        )


def test_workspace_asset_stays_with_retained_business_until_purge(custody, monkeypatch):
    from argus.domain.profile_images import ProfileImages
    from argus.domain.profile_images.objects import InMemoryProfileImageObjects
    from argus.domain.profile_images.store import PostgresProfileImageStore

    w = custody
    remover(w, monkeypatch)
    path = f"business/{w['space']}/identity/{'b' * 64}-source.webp"
    objects = InMemoryProfileImageObjects()
    objects.put(path, b"synthetic-private-image", "image/webp")
    images = ProfileImages(PostgresProfileImageStore(w["pool"]), objects)
    with w["pool"].connection() as db:
        db.execute(
            "insert into argus_private.business_workspace_assets(space_id,sha256,width,height) values(%s,%s,64,64)",
            (w["space"], "b" * 64),
        )
    deletion.close(w)
    assert (
        deletion.command(w, images=images).delete_account(user_id=w["old"]).status
        == "done"
    )
    assert objects.read(path) == b"synthetic-private-image"
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select count(*) from argus_private.business_workspace_assets where space_id=%s",
                (w["space"],),
            ).fetchone()[0]
            == 1
        )
    expiry(w)
    assert deletion.command(w, images=images).resume_pending(idle_seconds=0)["done"] == 1
    assert path not in objects.objects


@pytest.fixture
def logos(custody):
    """After the Business closes: a logo for it and for another Business of the
    same person, each named by its row and present in synthetic storage."""
    from argus.domain.profile_images import ProfileImages
    from argus.domain.profile_images.store import PostgresProfileImageStore

    from tests.profile_images_support import logo_address
    from tests.test_business_spaces_migration_postgres import space

    w, made = custody, []

    def make():
        with w["pool"].connection() as db:
            made.append(space(db, w["old"]))
        store = PostgresProfileImageStore(w["pool"])
        for space_id in (w["space"], made[0]):
            store.save("business", space_id, uuid4().hex * 2)
        paths = [logo_address(w["space"]), logo_address(made[0])]
        objects = LogoObjects(w["pool"], paths)
        return ProfileImages(store, objects), objects, made[0], paths

    yield make
    with w["pool"].connection() as db:
        delete_spaces(db, "id=any(%s::uuid[])", (made,))


def test_logo_object_goes_before_its_space_row_and_other_logos_stay(
    custody, logos, monkeypatch
):
    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    images, objects, other, (mine, theirs) = logos()
    expiry(w)
    assert deletion.command(w, images=images).resume_pending(idle_seconds=0)["done"] == 1
    # Erased once, while the space row and its logo row still named it.
    assert objects.erased == [(mine, (True, True))]
    assert set(objects.rows) == {theirs}
    with w["pool"].connection() as db:
        assert db.execute(
            "select space_id::text from public.business_logos where space_id=any(%s::uuid[])",
            ([w["space"], other],),
        ).fetchall() == [(other,)]


def test_failed_logo_erase_keeps_the_business_and_the_sweep_retries(
    custody, logos, monkeypatch
):
    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    images, objects, _, (mine, _theirs) = logos()
    expiry(w)
    before = graph._snapshot(w)
    objects.fail = True
    service = deletion.command(w, images=images)
    assert service.resume_pending(idle_seconds=0)["pending"] == 1
    assert graph._snapshot(w) == before and mine in objects.rows
    with w["pool"].connection() as db:
        assert db.execute(
            "select status,claim_id from argus_private.business_purge_runs where space_id=%s",
            (w["space"],),
        ).fetchone() == ("started", None)
        assert db.execute(
            "select count(*) from public.business_logos where space_id=%s", (w["space"],)
        ).fetchone() == (1,)
    objects.fail = False
    assert service.resume_pending(idle_seconds=0)["done"] == 1
    assert mine not in objects.rows
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select 1 from public.spaces where id=%s", (w["space"],)
            ).fetchone()
            is None
        )


def test_a_logo_without_picture_storage_holds_the_purge(custody, logos, monkeypatch):
    w = custody
    remover(w, monkeypatch)
    deletion.close(w)
    logos()
    expiry(w)
    before = graph._snapshot(w)
    with pytest.raises(BusinessPurgePending, match="business_logo_storage_unavailable"):
        PostgresBusinessPurge(w["pool"], w["objects"], deletion.Auth()).purge(
            space_id=w["space"]
        )
    assert graph._snapshot(w) == before


@pytest.mark.parametrize("owner_deleted", [False, True])
def test_a_pending_document_erase_goes_with_the_business(
    custody, monkeypatch, owner_deleted
):
    w = custody
    remover(w, monkeypatch)
    path = f"sealed/{uuid4()}/{'a' * 64}"
    prefix = f"{w['old']}/{uuid4()}/"
    w["objects"].rows[path] = b"left by a document purge"
    w["objects"].rows[f"{prefix}original.pdf"] = b"left by a legacy upload"
    with w["pool"].connection() as db:
        db.execute(
            "insert into argus_private.business_document_purges(space_id,document_ids,reason,pending_objects)"
            " values(%s,array[gen_random_uuid()],'expiry',%s)",
            (w["space"], [path, prefix]),
        )
    deletion.close(w)
    if owner_deleted:
        assert deletion.command(w).delete_account(user_id=w["old"]).status == "done"
    expiry(w)
    delete = w["objects"].delete
    monkeypatch.setattr(
        w["objects"],
        "delete",
        lambda prefix: (_ for _ in ()).throw(RuntimeError("storage unavailable")),
    )
    assert deletion.command(w).resume_pending(idle_seconds=0)["pending"] == 1
    monkeypatch.setattr(w["objects"], "delete", delete)
    assert deletion.command(w).resume_pending(idle_seconds=0)["done"] == 1
    assert path not in w["objects"].rows
    assert f"{prefix}original.pdf" not in w["objects"].rows
    with w["pool"].connection() as db:
        assert (
            db.execute(
                "select count(*) from argus_private.business_document_purges where space_id=%s",
                (w["space"],),
            ).fetchone()[0]
            == 0
        )
