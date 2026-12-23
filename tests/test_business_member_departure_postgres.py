"""A member's account deletion ends, whatever they did in someone else's Business,
and that Business keeps its approvals and its 606 as they were."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.domain.account_deletion.service import subject_hash
from argus.domain.business.activity.queries import read_activity
from argus.domain.business.contracts.actions import CaptureNote, ReviewDraft
from argus.domain.business.contracts.activity import ActivityFilters
from argus.domain.business.departures import PostgresBusinessDepartures
from argus.domain.business.fiscal_profile import set_profile
from argus.domain.business.reporting_store import read_export_source

from tests import test_business_account_deletion_postgres as deletion
from tests import test_business_attachment_preparation_postgres as bridge
from tests import test_business_custody_graph_postgres as graph
from tests import test_business_declaration_after_approval_postgres as records
from tests import test_business_dgii_postgres as dgii
from tests import test_business_document_delete_postgres as documents
from tests.business_accept_support import grant_member
from tests.tax_id_support import business_rnc

users = records.users
shared_actions = records.shared_actions
actions = records.actions
prepared = bridge.prepared
pytestmark = records.pytestmark
NCF = "B0100000071"
DECLARED = records.blank_declaration(category="02", services_amount="1000.00")


@pytest.fixture(autouse=True)
def _typed_notes(typed_notes_on: None) -> None:
    """A typed note names its author in its source key."""


@pytest.fixture
def world(prepared, users):
    """The owner's Business with one purchase the owner approved, and an Admin
    whose account is the one to delete."""

    service, owner, _, upload, _, _ = prepared
    set_profile(service.authority, owner, dgii.filer_change(business_rnc()), "rnc")
    w = SimpleNamespace(
        service=service,
        owner=owner,
        person=users["other"],
        member=grant_member(service, owner, users["other"], "admin"),
        space=str(owner.actor.space_id),
        upload=UUID(upload),
        funding=records.account_funding(records.cash_account(service, owner)),
        pool=service.authority.pool,
    )
    w.owners = _purchase(w, "B0100000070", w.owner)
    return w


def _purchase(w, ncf, approver):
    draft, version = records.captured(w.service, w.owner, ncf, w.funding, DECLARED)
    records.approved(w.service, approver, draft, version)
    return draft


def _approve(w):
    _purchase(w, NCF, w.member)


def _edit_accepted(w):
    edited = w.service.review(
        w.member,
        w.owners,
        ReviewDraft(
            version=w.service.dossier(w.member, w.owners).version,
            facts={"amount": {"state": "known", "value": "1280.00"}},
        ),
        str(uuid4()),
    )
    assert edited.outcome == "applied", edited


def _delete(w, document):
    answer = documents._act(documents._client(w.service, w.member), document, "delete")
    assert answer.status_code == 200, answer.text


def _delete_draft(w):
    draft, _ = records.captured(w.service, w.owner, NCF, w.funding)
    _delete(w, draft)


def _delete_draft_again(w):
    draft, _ = records.captured(w.service, w.owner, "B0100000072", w.funding)
    _delete(w, draft)


def _delete_unread_upload(w):
    _delete(w, documents._unread((w.service, w.member, None))[2])


def _upload(w):
    w.service.capture_attachment_preparation(w.member, w.upload, target=None)


def _give_the_uploader_access(w):
    with w.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set issuer_id=%s where space_id=%s and grantee_id=%s",
            (w.person, w.space, w.owner.owner_id),
        )
    owner = w.service.resolve_actor(w.owner.actor)
    w.service.capture_attachment_preparation(owner, w.upload, target=None)


def _type_a_note(w):
    w.service.capture(w.member, CaptureNote(text="Pagué algo"), str(uuid4()))


@dataclass(frozen=True)
class Work:
    """One thing a member does, the place that names them for it, and what the
    place reads once they are gone."""

    do: Callable
    named: str
    becomes: str = "alias"


_EVENTS = " from public.financial_import_events where owner_space_id=%(space)s"
_UPLOADS = (
    " from public.financial_document_extractions d"
    " join public.financial_source_connections c on c.id=d.connection_id"
    " where c.owner_space_id=%(space)s"
)
WORK = {
    "approved a record": Work(
        _approve, "resolution#>>'{approval_receipt,actor_id}'" + _EVENTS
    ),
    "deleted an open document": Work(
        _delete_draft, "resolution#>>'{deleted,actor,actor_id}'" + _EVENTS
    ),
    "deleted an upload nobody read": Work(
        _delete_unread_upload, "d.draft#>>'{resolution,deleted,actor,actor_id}'" + _UPLOADS
    ),
    "edited an accepted record": Work(
        _edit_accepted,
        "v.recorded_by::text from public.financial_record_revisions v"
        " join public.financial_records r on r.id=v.record_id"
        " join public.financial_accounts a on a.id=r.account_id"
        " where a.owner_space_id=%(space)s",
        becomes="nobody",
    ),
    "uploaded a file for reading": Work(
        _upload, "d.preparation_binding#>>'{actor,actor_id}'" + _UPLOADS
    ),
    "gave the uploader access": Work(
        _give_the_uploader_access, "d.preparation_binding#>>'{actor,issuer_id}'" + _UPLOADS
    ),
    "typed a note": Work(
        _type_a_note,
        "split_part(source_key,':',2) from public.business_sources"
        " where space_id=%(space)s and source_key like 'capture:%%'",
    ),
}


def _read(w, sql):
    with w.pool.connection() as db:
        return sorted(
            (value for (value,) in db.execute("select " + sql, {"space": w.space})),
            key=str,
        )


def _naming(w):
    """Every table of the database with a row that holds the person's id."""

    with w.pool.connection() as db:
        tables = db.execute(
            "select c.oid::regclass::text from pg_class c"
            " join pg_namespace n on n.oid=c.relnamespace"
            " where c.relkind in ('r','p') and n.nspname not in ('pg_catalog','information_schema')"
            " and has_table_privilege(c.oid,'select')"
        ).fetchall()
        assert len(tables) > 100
        rows = db.execute(
            " union all ".join(
                f"select '{table}' from {table} t where strpos(to_jsonb(t)::text,%(person)s)>0"
                for (table,) in tables
            ),
            {"person": w.person},
        ).fetchall()
    return sorted({table for (table,) in rows})


def _fiscal(w):
    """The 606 as the owner exports it, and the approved record behind each row."""

    manifest, rows = records.rows_606(w.service, w.owner)
    return (
        manifest["forms"],
        manifest["reconciliation"],
        rows,
        read_export_source(w.service.authority, w.owner).approved,
    )


def _alias(w):
    with w.pool.connection() as db:
        [(alias,)] = db.execute(
            "select actor_id::text from argus_private.business_departure_aliases where space_id=%s",
            (w.space,),
        ).fetchall()
    return alias


def _delete_account(w):
    outcome = deletion.command(
        {"pool": w.pool, "objects": graph.FakeObjects()}
    ).delete_account(user_id=w.person)
    assert outcome.status == "done"


@pytest.fixture
def after_the_departure(world, monkeypatch):
    """What the test wants to do as the account deletion ends its departure step."""

    steps = []
    detach = PostgresBusinessDepartures.detach

    def observed(self, **run):
        detach(self, **run)
        for step in steps:
            step(lambda: detach(self, **run))

    monkeypatch.setattr(PostgresBusinessDepartures, "detach", observed)
    return steps


@pytest.mark.parametrize("work", WORK)
def test_a_member_who_worked_there_can_delete_their_account(
    world, work, after_the_departure
):
    w, did = world, WORK[work]
    did.do(w)
    before, fiscal = _read(w, did.named), _fiscal(w)
    assert w.person in before
    assert fiscal[2]
    during = []
    after_the_departure.append(lambda _: during.append(_fiscal(w)))
    _delete_account(w)
    assert _naming(w) == []
    left = {"alias": _alias(w), "nobody": None}[did.becomes]
    assert _read(w, did.named) == sorted(
        (left if value == w.person else value for value in before), key=str
    )
    assert during == [fiscal]
    assert _fiscal(w) == fiscal


def _worked(w):
    for work in ("approved a record", "edited an accepted record", "uploaded a file for reading", "typed a note"):
        WORK[work].do(w)
    w.approved = _read(
        w, "id::text" + _EVENTS + f" and resolution#>>'{{approval_receipt,actor_id}}'='{w.person}'"
    )[0]
    _delete_unread_upload(w)


def test_a_run_the_old_step_left_stuck_ends_on_its_next_attempt(world):
    """The step used to rename the member in the ``business_*`` rows alone."""

    w = world
    _worked(w)
    fiscal = _fiscal(w)
    names = {}
    with w.pool.connection() as db:
        for place in ("resolution", "preparation_binding", "draft", "recorded_by"):
            table, key = {
                "resolution": ("financial_import_events", "id"),
                "recorded_by": ("financial_record_revisions", "id"),
            }.get(place, ("financial_document_extractions", "connection_id"))
            names[place] = table, key, db.execute(
                f"select {key},{place} from public.{table} where strpos({place}::text,%s)>0",
                (w.person,),
            ).fetchall()
    run, claim = graph.claim({"pool": w.pool, "old": w.person})
    PostgresBusinessDepartures(w.pool).detach(
        user_id=w.person, run_id=run, claim_id=claim
    )
    alias = _alias(w)
    with w.pool.connection() as db:
        db.execute("set local session_replication_role=replica")
        for place, (table, key, rows) in names.items():
            assert rows
            for row, value in rows:
                db.execute(
                    f"update public.{table} set {place}=%s where {key}=%s",
                    (psycopg.types.json.Jsonb(value) if isinstance(value, dict) else value, row),
                )
        db.execute(
            "update argus_private.account_deletion_runs"
            " set subject_hash=%s,claimed_until=now()-interval '1 second' where user_id=%s",
            (subject_hash(w.person), w.person),
        )
    with pytest.raises(AssertionError):
        assert _fiscal(w) == fiscal
    _delete_account(w)
    assert _alias(w) == alias
    assert _naming(w) == []
    assert _fiscal(w) == fiscal


def _whole_business(w):
    with w.pool.connection() as db:
        return {
            table: db.execute(
                f"select t.xmin::text,to_jsonb(t) from {table} t order by to_jsonb(t)::text"
            ).fetchall()
            for table in (
                "public.financial_import_events",
                "public.financial_record_revisions",
                "public.financial_document_extractions",
                "public.business_sources",
                "public.business_draft_revisions",
                "public.business_action_receipts",
                "public.business_client_grants",
                "argus_private.business_departure_aliases",
                "argus_private.business_custody_changes",
            )
        }


def test_a_second_departure_changes_nothing(world, after_the_departure):
    w = world
    _worked(w)
    seen = []

    def repeat(detach_again):
        seen.append(_whole_business(w))
        detach_again()
        seen.append(_whole_business(w))

    after_the_departure.append(repeat)
    _delete_account(w)
    once, twice = seen
    assert once["argus_private.business_departure_aliases"]
    assert not once["argus_private.business_custody_changes"]
    assert twice == once


def test_the_business_reads_the_departed_member_as_a_former_one(world):
    w = world
    _worked(w)
    _delete_draft_again(w)
    dossiers = [w.service.dossier(w.owner, draft) for draft in (w.approved, w.owners)]
    listed = read_activity(w.service.authority, w.owner, limit=50, filters=ActivityFilters())
    _delete_account(w)

    after = [w.service.dossier(w.owner, draft) for draft in (w.approved, w.owners)]
    assert after[0].approval_result.actor.shown_as == "former"
    assert after[1].approval_result == dossiers[1].approval_result
    for was, now in zip(dossiers, after, strict=True):
        assert now.approval_result.activity_id == was.approval_result.activity_id
        assert [entry.version for entry in now.history] == [
            entry.version for entry in was.history
        ]
    assert after[1].history[0].actor.shown_as == "former" or (
        after[1].history[-1].actor.shown_as == "former"
    )
    current, original = w.service.imports.money.history(
        user_id=w.owner.owner_id,
        activity_id=str(after[1].approval_result.activity_id),
        scope=w.owner.scope,
    )["items"]
    assert (current["recorded_by"], original["recorded_by"]) == (None, w.owner.owner_id)
    feed = read_activity(w.service.authority, w.owner, limit=50, filters=ActivityFilters())
    assert [item.action for item in feed.items] == [item.action for item in listed.items]
    former = [item for item in feed.items if item.actor and item.actor.shown_as == "former"]
    assert {"approve_expense", "delete_document"} <= {item.action for item in former}
