"""On real Postgres, «Leer de nuevo» works for any member whose role may
prepare (#2590). A read whose first grant still works stays with that grant,
whoever asks again. A read whose first grant is gone moves to the asker's live
grant with one ledger row. A member who may not prepare is refused."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.api.documents import documents_service, record_dispatch_preparation
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.authority import TrustedActor

from tests import test_business_attachment_preparation_postgres as shared
from tests import test_financial_accounts_postgres as database
from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import RECEIPT
from tests.business_reading_support import ROUTE
from tests.document_reads_support import read_receipt
from tests.ingestion.whatsapp_support import RECEIPT_PNG
from tests.test_business_reading_setting_postgres import (
    WEBHOOK,
    _email,
    _email_runtime,
    _reading,
    signed,
)
from tests.test_business_reading_setting_postgres import (
    pytestmark as _local_supabase,
)
from tests.test_business_rebind_postgres import _end_grant
from tests.test_business_scope_switch_routes_postgres import (  # noqa: F401
    API,
    _as,
    _upload,
    web,
)
from tests.test_whatsapp_held_refused_assign_postgres import _reader
from tests.test_whatsapp_receipt_read_postgres import (  # noqa: F401
    _capture,
    _draft,
    _rig,
    _route,
)

actions = shared.actions
prepared = shared.prepared
pytestmark = shared.pytestmark

CONFLICT = "business_preparation_binding_conflict"
DENIED = "business_permission_denied"


@pytest.fixture
def users():
    """The shared owner and editor (``other``), plus an admin and a viewer."""

    with psycopg.connect(database.DSN) as connection:
        ids = database._create_users(
            connection,
            ("owner", False),
            ("other", False),
            ("admin", False),
            ("viewer", False),
        )
        try:
            yield ids
        finally:
            database._delete_users(connection, ids)


def _members(prepared, users) -> dict[str, ActionContext]:  # noqa: ANN001
    """Each role's member of the Business, acting through their own grant."""

    service, context, _, _, _, _ = prepared
    space_id = context.actor.space_id
    with service.authority.pool.connection() as db:
        for role in ("admin", "viewer"):
            db.execute(
                "insert into public.business_client_grants"
                "(space_id,grantee_id,issuer_id,business_role) values (%s,%s,%s,%s)",
                (space_id, users[role], users["owner"], role),
            )
    people = {"owner": "owner", "editor": "other", "admin": "admin", "viewer": "viewer"}
    return {
        role: service.resolve_actor(
            TrustedActor(
                actor_id=UUID(users[label]), actor_kind="member", space_id=space_id
            )
        )
        for role, label in people.items()
    }


def _read_again(prepared, member: ActionContext, target=None):  # noqa: ANN001, ANN202
    service, _, _, cid, _, _ = prepared
    return service.capture_attachment_preparation(member, UUID(cid), target=target)


def _moves(pool, space_id) -> list[tuple[str, str, str, str]]:  # noqa: ANN001
    """Each binding move in the ledger, oldest first: the binding and grant it
    left, then the binding and grant it reached."""

    with pool.connection() as db:
        return [
            tuple(row)
            for row in db.execute(
                "select command->>'previous_binding_id', command->>'previous_grant_id',"
                " command->'binding'->>'binding_id',"
                " command->'binding'->'actor'->>'grant_id'"
                " from public.business_action_receipts where space_id=%s"
                " and command->>'action'='rebind_attachment' and outcome->>'outcome'='applied'"
                " order by created_at",
                (space_id,),
            ).fetchall()
        ]


def _bound(pool, connection_id: str) -> tuple[str, str]:  # noqa: ANN001
    with pool.connection() as db:
        return tuple(
            db.execute(
                "select preparation_binding->>'binding_id',"
                " preparation_binding->'actor'->>'grant_id'"
                " from public.financial_document_extractions where connection_id=%s",
                (connection_id,),
            ).fetchone()
        )


@pytest.mark.parametrize(
    ("first", "again", "first_grant"),
    [
        ("owner", "editor", "live"),
        ("editor", "owner", "live"),
        ("owner", "admin", "live"),
        ("editor", "admin", "revoked"),
        ("admin", "editor", "revoked"),
        ("editor", "owner", "expired"),
    ],
)
def test_a_member_who_may_prepare_reads_another_members_receipt_again(
    prepared,
    users,
    first: str,
    again: str,
    first_grant: str,  # noqa: ANN001
) -> None:
    service, context, _, cid, _, _ = prepared
    members = _members(prepared, users)
    pool, space_id = service.authority.pool, context.actor.space_id
    before = _read_again(prepared, members[first])
    if first_grant != "live":
        _end_grant(service, members[first].grant_id, first_grant)

    asked = _read_again(prepared, members[again])

    # A grant that still works keeps the read; a dead one hands it to the asker.
    runs_as = members[first if first_grant == "live" else again]
    assert (asked.actor.actor_id, asked.actor.actor_kind, asked.actor.grant_id) == (
        runs_as.actor.actor_id,
        "extractor",
        runs_as.grant_id,
    )
    assert (asked.connection_id, asked.source_sha256, asked.target) == (
        before.connection_id,
        before.source_sha256,
        before.target,
    )
    assert _bound(pool, cid) == (str(asked.binding_id), str(runs_as.grant_id))
    moved = (
        []
        if first_grant == "live"
        else [
            (
                str(before.binding_id),
                str(before.actor.grant_id),
                str(asked.binding_id),
                str(runs_as.grant_id),
            )
        ]
    )
    assert (asked.binding_id == before.binding_id) == (first_grant == "live")
    assert _moves(pool, space_id) == moved
    # Asking again changes nothing.
    assert _read_again(prepared, members[again]).binding_id == asked.binding_id
    assert _moves(pool, space_id) == moved
    result = shared.finish(prepared)
    assert result.outcome == "applied", result
    view = service.dossier(members[again], result.draft_id)
    assert view.history[-1].actor.grant_id == runs_as.grant_id


def test_a_member_who_may_not_prepare_is_refused_and_nothing_moves(
    prepared,
    users,  # noqa: ANN001
) -> None:
    service, context, _, cid, _, _ = prepared
    members = _members(prepared, users)
    before = _read_again(prepared, members["owner"])

    with pytest.raises(ActionError, match=DENIED):
        _read_again(prepared, members["viewer"])

    pool = service.authority.pool
    assert _bound(pool, cid) == (str(before.binding_id), str(members["owner"].grant_id))
    assert _moves(pool, context.actor.space_id) == []


def test_another_member_reading_into_a_different_draft_still_conflicts(
    prepared,
    users,  # noqa: ANN001
) -> None:
    service, context, _, cid, _, _ = prepared
    members = _members(prepared, users)
    before = _read_again(prepared, members["owner"])
    elsewhere = ExistingDraft(draft_id=uuid4(), version=1)

    for member in ("owner", "editor"):
        with pytest.raises(ActionError, match=CONFLICT):
            _read_again(prepared, members[member], target=elsewhere)

    pool = service.authority.pool
    assert _bound(pool, cid)[0] == str(before.binding_id)
    assert _moves(pool, context.actor.space_id) == []


@pytest.mark.parametrize("pressers", [("editor", "editor"), ("owner", "editor")])
def test_two_presses_at_once_on_a_dead_grant_move_the_read_once(
    prepared,
    users,
    pressers: tuple[str, str],  # noqa: ANN001
) -> None:
    service, context, _, cid, _, _ = prepared
    members = _members(prepared, users)
    pool, space_id = service.authority.pool, context.actor.space_id
    before = _read_again(prepared, members["admin"])
    _end_grant(service, members["admin"].grant_id, "revoked")

    with ThreadPoolExecutor(max_workers=2) as threads:
        pressed = list(
            threads.map(lambda who: _read_again(prepared, members[who]), pressers)
        )

    [move] = _moves(pool, space_id)
    assert move[:2] == (str(before.binding_id), str(before.actor.grant_id))
    assert _bound(pool, cid) == move[2:]
    assert {str(binding.binding_id) for binding in pressed} == {move[2]}
    assert move[3] in {str(members[who].grant_id) for who in pressers}


@pytest.mark.asyncio
async def test_a_member_reads_again_a_whatsapp_receipt_the_owner_sent(
    actions,
    users,  # noqa: ANN001
) -> None:
    world, extractor = _rig(actions, users)
    service, editor, _ = actions
    with pytest.MonkeyPatch.context() as failing:
        _reader(extractor, failing, {RECEIPT_PNG: "extraction_provider_failed"})
        connection_id = await _capture(world)
        await read_receipt(world.documents, world.alice, connection_id)
    assert _draft(world, connection_id).status == "needs_attention"
    pool, scope = service.authority.pool, world.business(world.alice)
    owner_grant = _bound(pool, connection_id)[1]
    assert owner_grant != str(editor.grant_id)

    # What the «Leer de nuevo» route does, as the editor.
    as_editor = world.documents.for_sender(str(editor.actor.actor_id), scope)
    as_editor.queue(
        user_id=world.alice, connection_id=connection_id, scope=scope, consent=True
    )
    record_dispatch_preparation(as_editor, world.alice, connection_id, scope=scope)
    await read_receipt(world.documents, world.alice, connection_id)

    # The owner's grant still works, so the read stays hers and runs.
    assert _draft(world, connection_id).status == "review_ready"
    assert _bound(pool, connection_id)[1] == owner_grant
    assert _moves(pool, scope.space_id) == []


@pytest.fixture
def business(web, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN001, ANN201, F811
    """Alice's Business with reading on and a local reader: Bob is its editor,
    Dave its admin or viewer as a test sets him."""

    web.documents, web.stub = documents_service(), ReceiptStub()
    monkeypatch.setattr(web.documents, "extractor", web.stub)
    monkeypatch.setattr(
        web.documents.business_receipt_consent, "route_resolver", lambda: ROUTE
    )
    monkeypatch.setattr(
        "argus.domain.ingestion.whatsapp.receipt_consent.receipt_provider_route",
        lambda: ROUTE,
    )
    assert _reading(web, True).status_code == 200
    with psycopg.connect(database.DSN) as db:
        [alice] = db.execute(
            "select id::text from public.business_client_grants where space_id=%s"
            " and grantee_id=%s and revoked_at is null",
            (web.alice.space_id, web.alice.id),
        ).fetchone()
    web.grants = {"alice": alice, "bob": web.grant_a, "dave": web.grant_d}
    return web


def _role(grant: str, role: str) -> None:
    with psycopg.connect(database.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role=%s where id=%s",
            (role, grant),
        )


def _press(world, who: str, receipt_id: str):  # noqa: ANN001, ANN202
    return world.client.post(
        f"{API}/business/receipts/{receipt_id}/prepare",
        headers={
            **_as(getattr(world, who), world.grants[who]),
            "Idempotency-Key": str(uuid4()),
            "X-Extraction-Consent": "true",
        },
    )


def _status(world, who: str, receipt_id: str) -> str:  # noqa: ANN001
    found = world.client.get(
        f"{API}/business/receipts/{receipt_id}",
        headers=_as(getattr(world, who), world.grants[who]),
    )
    assert found.status_code == 200, found.text
    return found.json()["status"]


def _failed_upload(world, who: str, faker) -> str:  # noqa: ANN001
    """A receipt ``who`` uploaded whose first read failed: «No se pudo leer»."""

    world.stub.failure = "image_unreadable"
    uploaded = _upload(
        world, getattr(world, who), RECEIPT + faker.binary(length=8), world.grants[who]
    )
    assert uploaded.status_code == 200, uploaded.text
    receipt_id = uploaded.json()["id"]
    assert world.stub.calls == [receipt_id]
    assert _status(world, who, receipt_id) == "needs_attention"
    return receipt_id


@_local_supabase
@pytest.mark.parametrize(
    ("uploader", "reader", "role", "uploader_grant"),
    [
        ("alice", "bob", "editor", "live"),
        ("bob", "alice", "owner", "live"),
        ("alice", "dave", "admin", "live"),
        ("bob", "alice", "owner", "revoked"),
        ("bob", "dave", "admin", "revoked"),
        ("dave", "bob", "editor", "revoked"),
    ],
)
def test_leer_de_nuevo_works_for_another_member_of_the_business(
    business,
    faker,
    uploader: str,
    reader: str,
    role: str,
    uploader_grant: str,  # noqa: ANN001
) -> None:
    world = business
    if reader != "alice":
        _role(world.grants[reader], role)
    receipt_id = _failed_upload(world, uploader, faker)
    pool, space_id = world.documents.business_actions.authority.pool, world.alice.space_id
    first = _bound(pool, receipt_id)
    assert first[1] == world.grants[uploader]
    if uploader_grant == "revoked":
        with psycopg.connect(database.DSN) as db:
            db.execute(
                "update public.business_client_grants set revoked_at=now() where id=%s",
                (world.grants[uploader],),
            )

    again = _press(world, reader, receipt_id)

    assert again.status_code == 200, again.text
    assert world.stub.calls == [receipt_id, receipt_id]
    assert _status(world, reader, receipt_id) == "review_ready"
    if uploader_grant == "live":
        assert _bound(pool, receipt_id) == first
        assert _moves(pool, space_id) == []
    else:
        assert _bound(pool, receipt_id)[1] == world.grants[reader]
        assert [(move[:2], move[3]) for move in _moves(pool, space_id)] == [
            (first, world.grants[reader])
        ]


@_local_supabase
def test_leer_de_nuevo_refuses_a_viewer_and_leaves_the_receipt_as_it_was(
    business,
    faker,  # noqa: ANN001
) -> None:
    world = business
    _role(world.grants["dave"], "viewer")
    receipt_id = _failed_upload(world, "alice", faker)
    pool = world.documents.business_actions.authority.pool
    first = _bound(pool, receipt_id)

    refused = _press(world, "dave", receipt_id)

    assert (refused.status_code, refused.json()["code"]) == (403, DENIED), refused.text
    assert world.stub.calls == [receipt_id]
    assert _status(world, "alice", receipt_id) == "needs_attention"
    assert _bound(pool, receipt_id) == first
    assert _moves(pool, world.alice.space_id) == []


@_local_supabase
def test_leer_de_nuevo_works_for_a_member_on_an_emailed_receipt(
    business,
    monkeypatch: pytest.MonkeyPatch,
    faker,  # noqa: ANN001
) -> None:
    world = business
    runtime, route = _email_runtime(
        world, monkeypatch, _email(RECEIPT + faker.binary(length=8))
    )
    body = json.dumps(
        {
            "type": "email.received",
            "data": {"email_id": str(uuid4()), "to": [route.recipient]},
        }
    ).encode()
    assert (
        world.client.post(WEBHOOK, content=body, headers=signed(body)).status_code == 202
    )
    world.stub.failure = "image_unreadable"
    assert asyncio.run(runtime.next())
    listed = world.client.get(
        f"{API}/business/receipts", params={"view": "all"}, headers=world.alice.headers
    ).json()["items"]
    [receipt_id] = [r["id"] for r in listed if not r["email_original"]]
    assert _status(world, "alice", receipt_id) == "needs_attention"
    pool = world.documents.business_actions.authority.pool
    first = _bound(pool, receipt_id)
    assert first[1] == world.grants["alice"]

    again = _press(world, "bob", receipt_id)

    assert again.status_code == 200, again.text
    assert world.stub.calls == [receipt_id, receipt_id]
    assert _status(world, "bob", receipt_id) == "review_ready"
    assert _bound(pool, receipt_id) == first
    assert _moves(pool, world.alice.space_id) == []


def test_the_ledger_names_the_member_who_took_over_a_dead_read(
    prepared,
    users,  # noqa: ANN001
) -> None:
    service, context, _, _, _, _ = prepared
    members = _members(prepared, users)
    _read_again(prepared, members["editor"])
    _end_grant(service, members["editor"].grant_id, "revoked")
    _read_again(prepared, members["admin"])

    with service.authority.pool.connection() as db:
        [row] = db.execute(
            "select actor_id::text, actor->>'actor_kind', actor->>'grant_id'"
            " from public.business_action_receipts"
            " where space_id=%s and command->>'action'='rebind_attachment'",
            (context.actor.space_id,),
        ).fetchall()
    assert tuple(row) == (
        str(members["admin"].actor.actor_id),
        "member",
        str(members["admin"].grant_id),
    )
